#!/usr/bin/env python3
"""Check that every predicate_mapping entry resolves in the Biolink Model (via bmt).

For every entry in predicate_mapping (string or object form, see claim_validator.py) it checks:
  - biolink_predicate and qualified_predicate are real Biolink PREDICATES, written as
    biolink:snake_case (bmt also accepts "has gene product" or other spellings, we do not);
  - every qualifier key is a real Biolink slot, and its value is one of the slot's permissible
    values when the slot's range is an enum (object_aspect_qualifier, object_direction_qualifier);
and, offline, that edge_types and predicate_mapping agree: every mapping has an edge_types entry
with the same biolink_predicate and qualifier_slots, and every edge_types entry with a non-null
biolink_predicate has a mapping (structural edges with a null predicate are exempt).

Usage:
  uv run python scientific-governance/claim-validation-harness/check_biolink_mappings.py
      [--edge-constraints PATH]     check another copy of the spec (e.g. a deliberately broken one)
      [--expect-version 4.4.4]      fail if bmt loaded a different Biolink Model version
Exit: 0 all resolve, 1 problems found, 2 could not run (bmt missing or the model could not load).
Needs network the first time: bmt downloads the pinned Biolink model YAML from GitHub.
"""
import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
import claim_validator as cv  # noqa: E402  (same directory)


class BmtBiolink:
    """The three questions this check asks of Biolink, answered by bmt. Tests substitute a fake."""

    def __init__(self, toolkit=None):
        if toolkit is None:
            import bmt
            toolkit = bmt.Toolkit()
        self.tk = toolkit

    def version(self):
        return self.tk.get_model_version()

    def is_predicate(self, curie):
        el = self.tk.get_element(curie)
        return el is not None and bool(self.tk.is_predicate(curie))

    def slot_range(self, slot):
        """(exists, permissible_values_or_None): None means the slot's range is not an enum."""
        el = self.tk.get_element(slot)
        if el is None or type(el).__name__ != "SlotDefinition":
            return False, None
        enum = self.tk.view.get_enum(el.range) if el.range else None
        return True, ([str(v) for v in enum.permissible_values] if enum is not None else None)


def check_mappings(edge_constraints, biolink):
    """Return a list of problem strings (empty = everything resolves)."""
    problems = []
    try:
        mapping = cv.normalize_predicate_mapping(edge_constraints)
    except cv.SpecError as e:
        return [str(e)]

    for edge, entry in mapping.items():
        where = f"predicate_mapping[{edge}]"
        pred = entry["biolink_predicate"]
        if not biolink.is_predicate(pred):
            problems.append(f"{where}: biolink_predicate {pred} is not a Biolink predicate")
        for key in cv.QUALIFIER_KEYS:
            if key not in entry:
                continue
            value = entry[key]
            exists, permissible = biolink.slot_range(key.replace("_", " "))
            if not exists:
                problems.append(f"{where}: {key} is not a Biolink slot")
            elif permissible is not None and value not in permissible:
                problems.append(
                    f"{where}: {key}={value!r} is not a permissible value "
                    f"({len(permissible)} allowed, e.g. {sorted(permissible)[:6]})")
            elif key == "qualified_predicate" and not biolink.is_predicate(value):
                problems.append(f"{where}: qualified_predicate {value} is not a Biolink predicate")
    problems += check_edge_types_agree(edge_constraints, mapping)
    return problems


def check_edge_types_agree(edge_constraints, mapping):
    """edge_types and predicate_mapping both state the mapping; flag any disagreement."""
    problems = []
    edge_types = edge_constraints.get("edge_types") or {}
    for edge, spec in edge_types.items():
        if isinstance(spec, dict) and spec.get("biolink_predicate") and edge not in mapping:
            problems.append(f"edge_types[{edge}]: has biolink_predicate {spec['biolink_predicate']!r} "
                            "but no entry in predicate_mapping")
    for edge, entry in mapping.items():
        spec = edge_types.get(edge)
        if spec is None:
            problems.append(f"predicate_mapping[{edge}]: no matching entry in edge_types")
            continue
        if spec.get("biolink_predicate") != entry["biolink_predicate"]:
            problems.append(
                f"{edge}: edge_types.biolink_predicate={spec.get('biolink_predicate')!r} but "
                f"predicate_mapping says {entry['biolink_predicate']!r}")
        want = {k: v for k, v in entry.items() if k in cv.QUALIFIER_KEYS}
        have = spec.get("qualifier_slots") or {}
        if have != want:
            problems.append(f"{edge}: edge_types.qualifier_slots={have} but predicate_mapping says {want}")
    return problems


def main(argv=None, biolink=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--edge-constraints", type=Path, default=cv.EDGE_CONSTRAINTS_PATH)
    ap.add_argument("--expect-version", help="fail unless bmt loaded exactly this Biolink Model version")
    args = ap.parse_args(argv)

    try:
        edge_constraints = yaml.safe_load(args.edge_constraints.read_text())
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    try:
        biolink = biolink or BmtBiolink()
        version = biolink.version()
    except Exception as e:  # bmt missing, or the model could not be downloaded
        print(f"ERROR: could not load the Biolink Model through bmt: {type(e).__name__}: {e}", file=sys.stderr)
        print("Biolink mapping check: could not run")
        return 2

    problems = []
    if args.expect_version and version != args.expect_version:
        problems.append(f"bmt loaded Biolink Model {version}, expected {args.expect_version}")
    problems += check_mappings(edge_constraints, biolink)

    n = len(edge_constraints.get("predicate_mapping") or {})
    for p in problems:
        print(f"  FAIL  {p}")
    if problems:
        print(f"Biolink mapping check: {len(problems)} problem(s) in {n} mappings (Biolink Model {version})")
        return 1
    print(f"Biolink mapping check: OK, all {n} mappings resolve (Biolink Model {version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
