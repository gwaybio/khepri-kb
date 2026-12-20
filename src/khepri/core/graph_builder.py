"""Deterministic Neo4j knowledge graph builder from accepted claims and Cypher seeds.

Claim files in `claims/accepted/*.json` are the source of truth. A build replaces
every non-Counter node inside a single transaction, verifies every structural
invariant against a deterministic plan computed from files alone, and commits only
when `--apply` is passed and all checks pass.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

LINK_TYPES = ("HAS_SUBJECT", "HAS_OBJECT")
COMPUTED = ("reinforced_by", "contradicted_by")
STALE_NODE_PROPS = (
    "extracted_by",
    "extraction_date",
    "curation_date",
    "curated_by",
    "graph_representation",
)


class BuildError(Exception):
    """Raised when accepted claim files or seeds cannot produce a valid graph plan."""


def split_statements(path: Path) -> list[str]:
    """Split a Cypher file on semicolons, dropping // comment lines."""
    out: list[str] = []
    for chunk in Path(path).read_text(encoding="utf-8").split(";"):
        stmt = "\n".join(
            line for line in chunk.split("\n") if not line.strip().startswith("//")
        ).strip()
        if stmt:
            out.append(stmt)
    return out


def schema_names(session: Any) -> dict[str, set[str]]:
    return {
        "constraints": {r["name"] for r in session.run("SHOW CONSTRAINTS YIELD name").data()},
        "indexes": {
            r["name"]
            for r in session.run(
                "SHOW INDEXES YIELD name, type WHERE type <> 'LOOKUP'"
            ).data()
        },
    }


def _load_repo_validator(repo_root: Path) -> Any:
    validator_path = (
        repo_root / "scientific-governance" / "claim-validation-harness" / "claim_validator.py"
    )
    spec = importlib.util.spec_from_file_location("khepri_claim_validator", validator_path)
    if spec is None or spec.loader is None:
        raise BuildError(f"Could not load claim validator at {validator_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def counter_floor(repo_root: Path) -> dict[str, int]:
    """Highest claim_id (C####+) and rejection_id (R####+) across claim folders."""
    top = {"claim_id": 0, "rejection_id": 0}
    one = re.compile(r"(C|R)(\d{4,})")
    for sub in ("accepted", "rejected", "pending", "secondary"):
        folder = Path(repo_root) / "claims" / sub
        if not folder.is_dir():
            continue
        for f in sorted(folder.glob("*.json")):
            candidates: list[Any] = [f.stem]
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                data = None
            if isinstance(data, dict):
                candidates.extend([data.get("claim_id"), data.get("resurrected_from")])
            for val in candidates:
                m = one.fullmatch(val) if isinstance(val, str) else None
                if m:
                    key = "claim_id" if m.group(1) == "C" else "rejection_id"
                    top[key] = max(top[key], int(m.group(2)))
    return top


def load_inputs(repo_root: Path, *, validate: bool = True) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    specs = root / "scientific-governance" / "scientific-claim-rules"
    node_schemas = yaml.safe_load((specs / "node_schemas.yaml").read_text(encoding="utf-8"))[
        "node_schemas"
    ]
    edge_types = yaml.safe_load((specs / "edge_constraints.yaml").read_text(encoding="utf-8"))[
        "edge_types"
    ]

    claims: list[dict[str, Any]] = []
    acc_dir = root / "claims" / "accepted"
    if acc_dir.is_dir():
        for f in sorted(acc_dir.glob("*.json")):
            j = json.loads(f.read_text(encoding="utf-8"))
            if j.get("status") != "accepted":
                raise BuildError(
                    f"{f.name}: status is {j.get('status')!r}, only accepted claims enter the graph"
                )
            if j.get("claim_id") != f.stem:
                raise BuildError(
                    f"{f.name}: claim_id {j.get('claim_id')!r} does not match the file name"
                )
            claims.append(j)

    if validate and claims:
        v = _load_repo_validator(root)
        schema, contract, rubric, edge_constraints = v.load_specs()
        bad = []
        for f in sorted(acc_dir.glob("*.json")):
            ok, errors = v.validate_file(f, schema, contract, rubric, edge_constraints)
            if not ok:
                bad.append(f"{f.name}: {errors}")
        if bad:
            raise BuildError("claim files that do not validate:\n  " + "\n  ".join(bad))

    names: dict[str, str] = {}
    csv_path = root / "knowledge-graph" / "seeds" / "entity_names.csv"
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if (row.get("name") or "").strip():
                    names[row["id"]] = row["name"].strip()

    seeds_dir = root / "knowledge-graph" / "seeds"
    seeds = sorted(seeds_dir.glob("0*.cypher")) if seeds_dir.is_dir() else []

    return {
        "root": root,
        "node_schemas": node_schemas,
        "edge_types": edge_types,
        "claims": claims,
        "names": names,
        "seeds": seeds,
        "counters": counter_floor(root),
    }


def _bare(value: str | None, prefix: str) -> str | None:
    return value[len(prefix) :] if value and value.startswith(prefix) else value


def make_plan(inp: dict[str, Any]) -> dict[str, Any]:
    """Compute the deterministic graph write plan from files alone (no DB connection)."""
    ns, et = inp["node_schemas"], inp["edge_types"]
    entity_labels = {lbl for lbl, s in ns.items() if "id" in s.get("required", [])}
    claim_fields = list(ns["Claim"]["required"]) + list(ns["Claim"]["optional"])
    errors: list[str] = []
    entities: dict[str, str] = {}
    pubs: dict[str, dict[str, Any]] = {}
    claims: list[dict[str, Any]] = []
    edges: dict[tuple[str, str, str, str], list[tuple[str, str]]] = defaultdict(list)

    for c in inp["claims"]:
        cid = c["claim_id"]
        t = c.get("semantic_triple")
        links: list[tuple[str, str]] = []
        for r in c["related_nodes"]:
            label, ident, lt = r["label"], r["identifier"], r.get("edge_type")
            if lt is None:
                errors.append(f"{cid}: related node {ident} has no edge_type (one of {sorted(LINK_TYPES)})")
                continue
            if label not in entity_labels:
                errors.append(f"{cid}: related node {ident} has label {label!r}, not an entity label")
            if lt not in LINK_TYPES:
                errors.append(f"{cid}: related node {ident} has edge_type {lt!r}")
            if entities.setdefault(ident, label) != label:
                errors.append(f"{cid}: {ident} is {label} here and {entities[ident]} elsewhere")
            links.append((lt, ident))

        if t:
            ids = {(lt, i) for lt, i in links}
            if ("HAS_SUBJECT", t["subject_id"]) not in ids or ("HAS_OBJECT", t["object_id"]) not in ids:
                errors.append(
                    f"{cid}: triple subject and object must both appear in related_nodes as HAS_SUBJECT / HAS_OBJECT"
                )
            if sum(1 for lt, _ in links if lt == "HAS_SUBJECT") != 1:
                errors.append(f"{cid}: a claim with a triple needs exactly one HAS_SUBJECT link")
            pol = t.get("result_polarity") or "positive"
            if t["predicate"] not in et or not et[t["predicate"]].get("biolink_predicate"):
                errors.append(f"{cid}: predicate {t['predicate']} is not in edge_constraints.yaml")
            else:
                s_label, o_label = entities.get(t["subject_id"]), entities.get(t["object_id"])
                spec = et[t["predicate"]]
                if s_label not in spec["from"] or o_label not in spec["to"]:
                    errors.append(
                        f"{cid}: {t['predicate']} from {s_label} to {o_label} violates edge_constraints.yaml"
                    )
            edges[(t["subject_id"], t["predicate"], t["object_id"], pol)].append((cid, c["source_date"]))
        elif any(lt == "HAS_SUBJECT" for lt, _ in links):
            errors.append(f"{cid}: a claim with no triple cannot have a HAS_SUBJECT link")

        props = {k: c[k] for k in claim_fields if k in c and c[k] is not None and k not in COMPUTED}
        lit = c.get("literature_history") or []
        props["reinforced_by"] = [e["pmid"] for e in lit if e["event"] == "reinforced_by"]
        props["contradicted_by"] = [e["pmid"] for e in lit if e["event"] == "contradicted_by"]

        pmid = _bare(c.get("source_pmid"), "PMID:")
        if not pmid:
            errors.append(f"{cid}: no source_pmid")
        else:
            p = pubs.setdefault(pmid, {"pmid": pmid})
            for key, val in (
                ("doi", _bare(c.get("source_doi"), "DOI:")),
                ("title", c.get("source_title")),
                ("year", c.get("source_year")),
            ):
                if val is None:
                    continue
                if p.setdefault(key, val) != val:
                    errors.append(
                        f"{cid}: Publication {pmid} {key} is {val!r} here and {p[key]!r} in another claim"
                    )

        claims.append({"claim_id": cid, "props": props, "pmid": pmid, "links": sorted(links), "triple": bool(t)})

    if errors:
        raise BuildError("\n".join(errors))

    summary = [
        {
            "subject": s,
            "predicate": pred,
            "object": o,
            "polarity": pol,
            "slabel": entities[s],
            "olabel": entities[o],
            "claim_ids": sorted(m[0] for m in members),
            "first_reported": min(m[1] for m in members),
        }
        for (s, pred, o, pol), members in sorted(edges.items())
    ]

    return {
        "entities": dict(sorted(entities.items())),
        "publications": dict(sorted(pubs.items())),
        "claims": claims,
        "edges": summary,
        "entity_labels": entity_labels,
        "edge_types": et,
        "names": inp["names"],
        "counters": inp["counters"],
        "seed_files": inp["seeds"],
    }


def _name_key(label: str) -> str:
    return "symbol" if label == "Gene" else "name"


def apply_plan(tx: Any, plan: dict[str, Any]) -> dict[str, Any]:
    """Replace graph content with the plan inside the caller's transaction."""
    run = lambda q, **k: tx.run(q, **k).consume()
    rep: dict[str, Any] = {"names": {"seed": 0, "table": 0, "id only": []}}
    run("MATCH (n) WHERE NOT n:Counter DETACH DELETE n")
    for f in plan["seed_files"]:
        for stmt in split_statements(f):
            run(stmt)
    run(
        "MATCH ()-[r]->() "
        "WHERE NOT type(r) IN ['HAS_SUBJECT', 'HAS_OBJECT', 'EXTRACTED_FROM'] "
        "AND r.result_polarity IS NULL SET r.result_polarity = 'positive'"
    )
    for name, floor in plan["counters"].items():
        run("MERGE (c:Counter {name: $n}) ON CREATE SET c.value = 0", n=name)
        run(
            "MATCH (c:Counter {name: $n}) "
            "SET c.value = CASE WHEN c.value >= $v THEN c.value ELSE $v END",
            n=name,
            v=floor,
        )
    existing = {
        r["id"]: (r["label"], r["name"])
        for r in tx.run(
            "MATCH (n) WHERE n.id IS NOT NULL "
            "RETURN n.id AS id, labels(n)[0] AS label, coalesce(n.name, n.symbol) AS name"
        ).data()
    }
    for ident, label in plan["entities"].items():
        if ident in existing:
            if existing[ident][0] != label:
                raise BuildError(f"{ident}: claims say {label}, seeds hold {existing[ident][0]}")
            if existing[ident][1]:
                rep["names"]["seed"] += 1
                continue
        nm = plan["names"].get(ident)
        q = f"MERGE (n:{label} {{id: $id}})" + (f" SET n.{_name_key(label)} = $name" if nm else "")
        run(q, id=ident, name=nm)
        if nm:
            rep["names"]["table"] += 1
        else:
            rep["names"]["id only"].append((ident, label))

    for p in plan["publications"].values():
        run(
            "MERGE (p:Publication {pmid: $pmid}) SET p += $props",
            pmid=p["pmid"],
            props={k: v for k, v in p.items() if k != "pmid"},
        )
    for c in plan["claims"]:
        run("CREATE (c:Claim) SET c = $props", props=c["props"])
        run(
            "MATCH (c:Claim {claim_id: $id}), (p:Publication {pmid: $pmid}) "
            "CREATE (c)-[:EXTRACTED_FROM]->(p)",
            id=c["claim_id"],
            pmid=c["pmid"],
        )
        for lt, ident in c["links"]:
            run(
                f"MATCH (c:Claim {{claim_id: $id}}), (e {{id: $e}}) CREATE (c)-[:{lt}]->(e)",
                id=c["claim_id"],
                e=ident,
            )
    for e in plan["edges"]:
        pred, sl, ol = e["predicate"], e["slabel"], e["olabel"]
        run(
            f"MATCH (a:{sl} {{id: $s}}), (b:{ol} {{id: $o}}) "
            f"MERGE (a)-[r:{pred} {{result_polarity: $pol}}]->(b) "
            "SET r.claim_ids = $ids, r.first_reported = $first",
            s=e["subject"],
            o=e["object"],
            pol=e["polarity"],
            ids=e["claim_ids"],
            first=e["first_reported"],
        )
    for pred, spec in plan["edge_types"].items():
        if spec.get("biolink_predicate") and pred not in LINK_TYPES:
            props = {"biolink_predicate": spec["biolink_predicate"], **(spec.get("qualifier_slots") or {})}
            run(f"MATCH ()-[r:{pred}]->() SET r += $props", props=props)
    return rep


def _scalar(tx: Any, q: str, **k: Any) -> Any:
    return tx.run(q, **k).single()[0]


def verify_graph(tx: Any, plan: dict[str, Any]) -> list[tuple[str, bool, str]]:
    res: list[tuple[str, bool, str]] = []
    add = lambda n, ok, d="": res.append((n, bool(ok), d))
    n_claims = len(plan["claims"])
    add("Claim nodes equal accepted files", _scalar(tx, "MATCH (c:Claim) RETURN count(c)") == n_claims, f"{n_claims}")
    bad = 0
    for c in plan["claims"]:
        got = tx.run("MATCH (c:Claim {claim_id: $id}) RETURN properties(c) AS p", id=c["claim_id"]).single()["p"]
        bad += got != c["props"]
    add("every Claim node holds exact schema properties", bad == 0, f"{bad} differ")
    n_links = sum(len(c["links"]) for c in plan["claims"])
    add(
        "HAS_SUBJECT + HAS_OBJECT links match related_nodes",
        _scalar(tx, "MATCH (:Claim)-[r:HAS_SUBJECT|HAS_OBJECT]->() RETURN count(r)") == n_links,
        f"{n_links}",
    )
    add(
        "one EXTRACTED_FROM per claim",
        _scalar(tx, "MATCH (:Claim)-[r:EXTRACTED_FROM]->(:Publication) RETURN count(r)") == n_claims,
    )
    add(
        "Publication nodes equal source papers",
        _scalar(tx, "MATCH (p:Publication) RETURN count(p)") == len(plan["publications"]),
        f"{len(plan['publications'])}",
    )
    add("no ABOUT edge", _scalar(tx, "MATCH ()-[r]->() WHERE type(r) = 'ABOUT' RETURN count(r)") == 0)
    add(
        "no stale property on any node",
        _scalar(
            tx,
            "MATCH (n) UNWIND keys(n) AS k WITH k "
            "WHERE k IN $stale OR k IN ['subject','subject_id','object','object_id','predicate'] RETURN count(*)",
            stale=list(STALE_NODE_PROPS),
        )
        == 0,
    )
    claims_by_edge = {
        (r["s"], r["t"], r["o"], r["p"]): (r["ids"], r["fr"])
        for r in tx.run(
            "MATCH (a)-[e]->(b) WHERE e.claim_ids IS NOT NULL "
            "RETURN a.id AS s, type(e) AS t, e.result_polarity AS p, b.id AS o, "
            "e.claim_ids AS ids, e.first_reported AS fr"
        ).data()
    }
    want = {
        (e["subject"], e["predicate"], e["object"], e["polarity"]): (e["claim_ids"], e["first_reported"])
        for e in plan["edges"]
    }
    add("summary edges match claims", claims_by_edge == want, f"{len(want)} edges")
    add(
        "no duplicate entity id",
        _scalar(
            tx,
            "MATCH (n) WHERE n.id IS NOT NULL WITH n.id AS i, count(*) AS k WHERE k > 1 RETURN count(*)",
        )
        == 0,
    )
    ctr = {r["n"]: r["v"] for r in tx.run("MATCH (c:Counter) RETURN c.name AS n, c.value AS v").data()}
    add(
        "counters at or above folder floor",
        all(ctr.get(k, -1) >= v for k, v in plan["counters"].items()),
        str(ctr),
    )
    return res


def canonical_graph(tx: Any) -> dict[str, list[str]]:
    j = lambda x: json.dumps(x, sort_keys=True, default=str)
    nodes = tx.run("MATCH (n) RETURN labels(n) AS l, properties(n) AS p").data()
    rels = tx.run(
        "MATCH (a)-[e]->(b) RETURN labels(a) AS al, properties(a) AS ap, "
        "type(e) AS t, properties(e) AS ep, labels(b) AS bl, properties(b) AS bp"
    ).data()
    return {
        "nodes": sorted(j([sorted(n["l"]), n["p"]]) for n in nodes),
        "rels": sorted(j([sorted(r["al"]), r["ap"], r["t"], r["ep"], sorted(r["bl"]), r["bp"]]) for r in rels),
    }


def graph_counts(tx: Any) -> dict[str, Any]:
    r = lambda q: {x["k"]: x["n"] for x in tx.run(q).data()}
    return {
        "nodes by label": r("MATCH (n) RETURN labels(n)[0] AS k, count(*) AS n ORDER BY k"),
        "relationships by type": r("MATCH ()-[e]->() RETURN type(e) AS k, count(*) AS n ORDER BY k"),
        "total": tx.run(
            "MATCH (n) WITH count(n) AS nodes MATCH ()-[e]->() RETURN nodes, count(e) AS edges"
        )
        .single()
        .data(),
    }


def run_build_graph(
    repo_root: Path,
    *,
    apply: bool = False,
    schema: bool = False,
    check: bool = False,
    schema_only: bool = False,
    user: str = "neo4j",
    close_issues: bool = True,
    cfg: Any = None,
) -> int:
    """Execute deterministic build/check/schema workflow against Neo4j.

    After a live ``--apply`` (port :7687 with ``KHEPRI_BUILD_LIVE=1``) commits, extractor paper issues
    whose PMIDs were built and have nothing pending are closed (``close_issues=False`` skips it).
    """
    from neo4j import GraphDatabase

    if schema_only and (apply or schema or check):
        raise ValueError("--schema-only cannot be combined with --apply, --schema, or --check")

    plan = make_plan(load_inputs(repo_root))

    uri = os.environ.get("NEO4J_URI")
    pw = os.environ.get("NEO4J_PASSWORD")
    if not uri:
        raise RuntimeError("NEO4J_URI is not set in the environment.")
    if not pw:
        raise RuntimeError("NEO4J_PASSWORD is not set in the environment.")
    if (apply or schema_only) and uri.rstrip("/").endswith(":7687") and os.environ.get("KHEPRI_BUILD_LIVE") != "1":
        raise RuntimeError(
            "--apply and --schema-only on live port :7687 require KHEPRI_BUILD_LIVE=1. "
            "Rehearse on a scratch instance first."
        )

    driver = GraphDatabase.driver(uri, auth=(user, pw))
    try:
        driver.verify_connectivity()
        with driver.session() as session:
            if schema_only:
                before = schema_names(session)
                for f in sorted((repo_root / "knowledge-graph" / "schema").glob("*.cypher")):
                    for stmt in split_statements(f):
                        session.run(stmt).consume()
                    print(f"schema: {f.name}")
                after = schema_names(session)
                for kind in ("constraints", "indexes"):
                    print(f"{kind}: before={len(before[kind])} after={len(after[kind])}")
                return 0

            if apply and schema:
                for f in sorted((repo_root / "knowledge-graph" / "schema").glob("*.cypher")):
                    for stmt in split_statements(f):
                        session.run(stmt).consume()

            tx = session.begin_transaction()
            try:
                before_snap = canonical_graph(tx) if check else None
                rep = apply_plan(tx, plan)
                checks = verify_graph(tx, plan)
                cnt = graph_counts(tx)
                print(
                    f"built from {len(plan['claims'])} accepted claims, "
                    f"{len(plan['seed_files'])} seeds -> {cnt['total']}"
                )
                print(
                    f"entity names: seed={rep['names']['seed']} "
                    f"table={rep['names']['table']} id_only={len(rep['names']['id only'])}"
                )
                for name, ok, detail in checks:
                    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail and not ok else ""))

                all_ok = all(c[1] for c in checks)
                if check:
                    same = before_snap == canonical_graph(tx)
                    print(f"running graph equals fresh build: {same}")
                    tx.rollback()
                    return 0 if (all_ok and same) else 1
                if apply and all_ok:
                    tx.commit()
                    print("COMMITTED")
                    live = uri.rstrip("/").endswith(":7687")
                    if live and close_issues and cfg is not None:
                        _autoclose_graphed_issues(repo_root, cfg, set(plan["publications"]))
                    return 0
                tx.rollback()
                print("ROLLED BACK" + ("" if all_ok else " (check failed)"))
                return 0 if all_ok else 1
            except Exception:
                tx.rollback()
                raise
    finally:
        driver.close()


def _autoclose_graphed_issues(repo_root: Path, cfg: Any, built_pmids: set[str]) -> None:
    """Close graphed extractor paper issues; a failure is reported but never fails the committed build."""
    from khepri.core.issues import close_graphed_issues

    try:
        res = close_graphed_issues(repo_root, cfg, built_pmids=built_pmids, apply=True)
    except Exception as exc:  # noqa: BLE001 - the graph is already committed
        print(f"close-graphed-issues: skipped ({exc})")
        return
    print(f"close-graphed-issues: eligible={res['eligible']} closed={res['closed_count']} errors={len(res['errors'])}")
    for err in res["errors"]:
        print(f"  ERROR #{err['number']} (PMID:{err['pmid']}): {err['error']}")
