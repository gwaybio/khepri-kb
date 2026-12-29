#!/usr/bin/env python3
"""Read-only Model Context Protocol (MCP) Oracle server for a Khepri-KB knowledge graph.

WHY:
  A Khepri-KB knowledge graph compiles evidence-graded disease claims and typed Biolink
  relationships into an embedded LadybugDB (.lbug) database, but querying it previously required writing
  raw Cypher or reading JSON files directly. Because ~89% of accepted claims are claim-only
  (linked to entities via HAS_SUBJECT/HAS_OBJECT with verbatim source_quote, evidence_strength,
  and publication provenance), a hybrid MCP toolset lets any MCP client (Claude Desktop, Antigravity,
  Cursor, Hermes) resolve entities, run BM25 full-text search with temporal/strength filters,
  traverse bounded multi-hop biological paths, and run read-only analytical Cypher queries.

WHAT:
  * Schema-driven from scientific-governance/scientific-claim-rules/{node_schemas.yaml,edge_constraints.yaml}
    (zero hardcoded entity labels or Biolink predicate lists).
  * Read-only LadybugBackend over a local .lbug file (default knowledge-graph/<slug>.lbug),
    using native BM25 FTS over Claim.claim_text with graceful fallback when the FTS index is absent.
  * Exposes 11 deterministic, read-only MCP tools returning strict JSON dicts (never prose):
      1. resolve_entity(query, label=None, limit=10)
      2. search_claims(query, entity_curies=None, min_strength=None, as_of_year=None, limit=20)
      3. get_entity_neighborhood(curie, as_of_year=None, limit=25)
      4. find_paths(source_curie, target_curie, max_hops=3, limit=10)
      5. get_schema()
      6. run_cypher_readonly(query, limit=50)
      7. list_assertions(verdict=None, status="accepted", limit=25)
      8. get_assertion(assertion_id)
      9. get_assertions_for_entity(entity_id)
     10. get_dependent_assertions(claim_id)
     11. search_claims_rrf(query, entities=None, rev="HEAD", limit=25)

WHAT IT DELIBERATELY DOES NOT DO:
  * Never mutates LadybugDB, claim JSON files, seeds, or GitHub issues.
  * Never synthesizes prose answers—returns raw structured evidence payloads so the calling LLM
    or researcher can cite exact claim_ids, PMIDs, evidence_strength, and verbatim source_quotes.

SAFETY:
  * LadybugDB opens with read_only=True.
  * run_cypher_readonly() strips comments and string literals before rejecting any write/DDL/IO
    clause (CREATE, MERGE, DELETE, DETACH, SET, REMOVE, DROP, ALTER, COPY, LOAD, INSTALL, ATTACH,
    FOREACH, CHECKPOINT, USE) and any non-allowlisted CALL procedure, and enforces a row cap.

USAGE:
  uv run --extra mcp khepri mcp
  uv run --extra mcp khepri mcp --db knowledge-graph/<slug>.lbug
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any, Protocol

import requests
import yaml

from khepri.config import find_repo_root, load_config
ROOT = Path.cwd()
SPECS_DIR = ROOT / "scientific-governance" / "scientific-claim-rules"
DEFAULT_DB = ROOT / "knowledge-graph" / "kb.lbug"
DEFAULT_CLAIMS_DIR = ROOT / "claims" / "accepted"
SRI_NAME_RESOLVER_URL = "https://name-resolution-sri.renci.org/lookup"

_ASSERTION_GRAPH_MOD: Any | None = None
_GROUP_CLAIMS_MOD: Any | None = None

_CYPHER_GET_ASSERTION = (
    "MATCH (a:Assertion {id: $assertion_id}) "
    "RETURN a.id AS assertion_id, a.question AS question, a.statement AS statement, "
    "a.scope AS scope, a.verdict AS verdict, "
    "a.independent_study_count AS independent_study_count, "
    "a.status AS status, a.corpus_commit AS corpus_commit"
)


def _load_assertion_graph():
    from khepri.core import assertion_graph
    return assertion_graph


def _load_group_claims():
    from khepri.core import search
    return search


def _build_list_assertions_query(
    verdict: str | None = None,
    status: str | None = "accepted",
) -> tuple[str, dict[str, Any]]:
    """Build a parameterized Cypher query for listing Assertions in LadybugDB."""
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if status is not None:
        clauses.append("a.status = $status")
        params["status"] = status
    if verdict is not None:
        clauses.append("a.verdict = $verdict")
        params["verdict"] = verdict
    where = ("WHERE " + " AND ".join(clauses) + " ") if clauses else ""
    query = (
        f"MATCH (a:Assertion) {where}"
        "RETURN a.id AS assertion_id, a.question AS question, a.statement AS statement, "
        "a.scope AS scope, a.verdict AS verdict, "
        "a.independent_study_count AS independent_study_count, "
        "a.status AS status, a.corpus_commit AS corpus_commit "
        "ORDER BY a.id"
    )
    return query, params

# Optional domain abbreviations expanded during entity resolution
ENTITY_SYNONYMS: dict[str, str] = {
    "erk": "MAPK1",
    "mek": "MAP2K1",
    "ras": "HRAS",
}

# Read-only Cypher validation regexes
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_STRING_LIT_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:``|[^`])*`")
_FORBIDDEN_CYPHER_RE = re.compile(
    r"\b("
    r"CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|ALTER|COPY|LOAD|"
    r"INSTALL|UNINSTALL|ATTACH|EXPORT|IMPORT|FOREACH|CHECKPOINT|USE"
    r")\b",
    re.IGNORECASE,
)
_CALL_PROC_RE = re.compile(r"\bCALL\s+([A-Za-z_][\w.]*)", re.IGNORECASE)
_READONLY_CALL_ALLOWLIST = frozenset({
    "query_fts_index",
    "show_tables",
    "table_info",
    "db.labels",
    "db.relationshiptypes",
    "db.propertykeys",
})


class ReadOnlyViolationError(ValueError):
    """Raised when a Cypher query attempts a write, DDL, or disallowed procedure call."""


def validate_readonly_cypher(query: str) -> str:
    """Validate that a Cypher query is strictly read-only. Returns stripped query or raises ReadOnlyViolationError."""
    if not isinstance(query, str) or not query.strip():
        raise ReadOnlyViolationError("Cypher query must be a non-empty string.")
    q = query.strip()

    # Strip comments and string literals before keyword scanning
    cleaned = _BLOCK_COMMENT_RE.sub(" ", q)
    cleaned = _LINE_COMMENT_RE.sub(" ", cleaned)
    cleaned = _STRING_LIT_RE.sub("''", cleaned)

    # Reject multi-statement queries (a semicolon followed by non-whitespace)
    parts = [p.strip() for p in cleaned.split(";") if p.strip()]
    if len(parts) > 1:
        raise ReadOnlyViolationError("Multiple semicolon-separated Cypher statements are not permitted.")

    m = _FORBIDDEN_CYPHER_RE.search(cleaned)
    if m:
        raise ReadOnlyViolationError(f"Write/DDL clause '{m.group(1).upper()}' is forbidden in read-only mode.")

    for cm in _CALL_PROC_RE.finditer(cleaned):
        proc = cm.group(1).lower()
        if proc not in _READONLY_CALL_ALLOWLIST:
            raise ReadOnlyViolationError(
                f"Procedure CALL '{cm.group(1)}' is not in the read-only allowlist."
            )

    return q.rstrip(";").strip()


def load_governance_schema(root: Path = ROOT) -> dict[str, Any]:
    """Load node labels, entity name columns, Biolink predicates, and Claim properties from governance YAML."""
    specs = Path(root) / "scientific-governance" / "scientific-claim-rules"
    node_schemas = yaml.safe_load((specs / "node_schemas.yaml").read_text(encoding="utf-8"))["node_schemas"]
    edge_types = yaml.safe_load((specs / "edge_constraints.yaml").read_text(encoding="utf-8"))["edge_types"]

    entity_labels = sorted(lbl for lbl, spec in node_schemas.items() if "id" in spec.get("required", []))
    name_cols_by_label: dict[str, list[str]] = {}
    for lbl in entity_labels:
        spec = node_schemas[lbl]
        all_cols = list(spec.get("required", [])) + list(spec.get("optional", []))
        preferred = [c for c in ("name", "symbol", "title", "hgvs_protein", "hgvs_cdna", "nct_id", "hpo_id", "id") if c in all_cols]
        name_cols_by_label[lbl] = preferred or ["id"]

    bio_predicates = sorted(pred for pred, spec in edge_types.items() if spec.get("biolink_predicate"))
    claim_spec = node_schemas["Claim"]

    return {
        "node_schemas": node_schemas,
        "edge_types": edge_types,
        "entity_labels": entity_labels,
        "all_node_labels": sorted(node_schemas.keys()),
        "name_cols_by_label": name_cols_by_label,
        "bio_predicates": bio_predicates,
        "claim_properties": {
            "required": list(claim_spec.get("required", [])),
            "optional": list(claim_spec.get("optional", [])),
        },
    }


def _format_pmid(raw: Any) -> str | None:
    """Normalize a bare or prefixed PubMed ID to `'PMID:<digits>'` (or None if empty)."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    return s if s.upper().startswith("PMID:") else f"PMID:{s}"


def _parse_year(val: Any) -> int | None:
    """Extract a 4-digit integer year from an int or ISO date string, returning None if unparseable."""
    if val is None:
        return None
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if len(s) >= 4 and s[:4].isdigit():
        return int(s[:4])
    return None


def _source_metadata(claims_dir: Path | None, claim_id: str) -> dict:
    """Only expose the quoted evidence and its recorded assay, never infer missing assays."""
    data = {}
    if claims_dir and re.fullmatch(r"C[0-9]+", claim_id or ""):
        try:
            data = json.loads((claims_dir / f"{claim_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {key: data.get(key) for key in ("source_quote", "assay")}


def sri_name_lookup(query: str, *, limit: int = 10, timeout: float = 3.0) -> list[str]:
    """Query SRI Name Resolver for candidate CURIEs matching free-text synonyms; returns [] on any error."""
    q = query.strip()
    if not q:
        return []
    try:
        resp = requests.get(
            SRI_NAME_RESOLVER_URL,
            params={"string": q, "limit": limit},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        if not isinstance(payload, list):
            return []
        curies: list[str] = []
        seen: set[str] = set()
        for item in payload:
            if isinstance(item, dict):
                cid = item.get("curie")
                if isinstance(cid, str) and cid and cid not in seen:
                    seen.add(cid)
                    curies.append(cid)
        return curies
    except Exception:
        return []


def _score_entity_match(query_lc: str, expanded_lc: str, curie: str, display: str) -> int:
    """Rank entity match quality (higher is better; 0 means no match)."""
    cid_lc = curie.lower()
    disp_lc = (display or "").lower()
    for term in (query_lc, expanded_lc):
        if not term:
            continue
        if cid_lc == term:
            return 100
        if disp_lc == term:
            return 95
        if disp_lc.startswith(term) or cid_lc.startswith(term):
            return 80
        if term in disp_lc or term in cid_lc:
            return 60
    # Token overlap fallback for multi-word queries
    tokens = [t for t in re.split(r"\s+", expanded_lc) if len(t) >= 2]
    if tokens and all(t in disp_lc or t in cid_lc for t in tokens):
        return 50
    return 0


class GraphBackend(Protocol):
    """Thin read-only backend protocol for the Khepri oracle service."""

    backend_name: str

    def resolve_entity(self, query: str, label: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """Resolve free text or CURIE to ranked `{curie, label, name, match_score}` dicts."""
        ...

    def search_claims(
        self,
        query: str,
        entity_curies: list[str] | None = None,
        min_strength: int | None = None,
        as_of_year: int | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search accepted claims with optional entity, evidence-strength, and `as_of_year` filters."""
        ...

    def get_entity_neighborhood(
        self, curie: str, as_of_year: int | None = None, limit: int = 25
    ) -> dict[str, Any]:
        """Return `{found, entity, summary_edges, total_summary_edges, linked_claims}` for one CURIE."""
        ...

    def get_entity_info(self, curie: str) -> dict[str, Any] | None:
        """Look up `{curie, label, name}` for a single entity CURIE, or None if absent."""
        ...

    def get_bio_adjacency(self) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """Return `(node_info_by_curie, adjacency_lists)` over typed Biolink entity edges for BFS."""
        ...

    def get_counts(self) -> dict[str, Any]:
        """Return live node/edge counts by label/type plus `fts_enabled` status."""
        ...

    def run_cypher_readonly(self, query: str, limit: int = 50) -> dict[str, Any]:
        """Validate and execute a strictly read-only Cypher query, returning `{columns, rows, row_count, truncated}`."""
        ...

    def list_assertions(
        self, verdict: str | None = None, status: str = "accepted", limit: int = 25
    ) -> list[dict[str, Any]]:
        """List Assertion nodes filtered by optional `verdict` and `status`."""
        ...

    def get_assertion(self, assertion_id: str) -> dict[str, Any]:
        """Fetch one Assertion node and its cited Claim + Publication evidence."""
        ...

    def get_assertions_for_entity(self, entity_id: str) -> list[dict[str, Any]]:
        """Find Assertions linked to `entity_id` via 2-hop CITES_CLAIM -> HAS_SUBJECT|HAS_OBJECT."""
        ...

    def get_dependent_assertions(self, claim_id: str) -> list[dict[str, Any]]:
        """Reverse lookup: find Assertions citing `claim_id`."""
        ...

    def close(self) -> None:
        """Release underlying database connections/handles."""
        ...


# --------------------------------------------------------------------------------------
# LadybugDB Read-Only Adapter (Default)
# --------------------------------------------------------------------------------------
class LadybugBackend:
    """Read-only LadybugDB adapter over a single .lbug file."""

    backend_name = "ladybug"

    def __init__(self, db_path: Path, schema: dict[str, Any]):
        """Open a `.lbug` database in strict `read_only=True` mode and detect whether FTS is available."""
        try:
            import ladybug as lb
        except ImportError as exc:
            raise RuntimeError(
                "ladybug is not installed. Run with:\n"
                "  uv run --extra mcp khepri mcp"
            ) from exc

        self.db_path = Path(db_path).resolve()
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"LadybugDB file not found: {self.db_path}\n"
                "Build one with: uv run python scripts/build_ladybug.py --fts"
            )
        self.schema = schema
        self._db = lb.Database(str(self.db_path), read_only=True)
        self._conn = lb.Connection(self._db)
        self._has_fts = self._detect_fts()

    def _detect_fts(self) -> bool:
        """Return True if the LadybugDB FTS extension and `Claim.claim_text_idx` index are usable."""
        try:
            self._conn.execute("LOAD fts")
            self._conn.execute(
                "CALL QUERY_FTS_INDEX('Claim', 'claim_text_idx', 'gene') RETURN node.claim_id LIMIT 1"
            ).get_all()
            return True
        except Exception:
            return False

    def _rows(self, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Execute a read-only parameterized Cypher query and return rows as `{column: value}` dicts."""
        res = self._conn.execute(query, params or {})
        cols = res.get_column_names()
        return [dict(zip(cols, row)) for row in res.get_all()]

    def _single(self, query: str, params: dict[str, Any] | None = None) -> Any:
        """Execute a read-only Cypher query and return the first column of the first row."""
        res = self._conn.execute(query, params or {})
        return res.get_next()[0]

    def _existing_rel_tables(self) -> set[str]:
        """Return the set of relationship table names currently present in the `.lbug` catalog."""
        return {r["name"] for r in self._rows("CALL show_tables() RETURN name, type") if r["type"] == "REL"}

    def _existing_node_tables(self) -> set[str]:
        """Return the set of node table names currently present in the `.lbug` catalog."""
        return {r["name"] for r in self._rows("CALL show_tables() RETURN name, type") if r["type"] == "NODE"}

    def _display_expr(self, label: str, var: str = "n") -> str:
        """Build a Cypher `coalesce(...)` expression for a label's display-name columns from `node_schemas.yaml`."""
        cols = self.schema["name_cols_by_label"].get(label, ["id"])
        if len(cols) == 1:
            return f"{var}.{cols[0]}"
        return "coalesce(" + ", ".join(f"{var}.{c}" for c in cols) + ")"

    def resolve_entity(self, query: str, label: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """Match free text, domain abbreviations, or CURIEs across entity node tables, ranked by match score."""
        q_clean = query.strip()
        if not q_clean:
            return []
        q_lc = q_clean.lower()
        expanded_lc = ENTITY_SYNONYMS.get(q_lc, q_lc).lower()

        existing_nodes = self._existing_node_tables()
        target_labels = [label] if label else self.schema["entity_labels"]
        target_labels = [lbl for lbl in target_labels if lbl in self.schema["entity_labels"] and lbl in existing_nodes]

        matches: list[tuple[int, dict[str, Any]]] = []
        for lbl in target_labels:
            disp_expr = self._display_expr(lbl, "n")
            for row in self._rows(f"MATCH (n:{lbl}) RETURN n.id AS id, {disp_expr} AS display_name"):
                cid = row["id"]
                disp = row["display_name"] or cid
                score = _score_entity_match(q_lc, expanded_lc, cid, disp)
                if score > 0:
                    matches.append((score, {"curie": cid, "label": lbl, "name": disp, "match_score": score}))

        matches.sort(key=lambda item: (-item[0], len(item[1]["name"]), item[1]["curie"]))
        return [m[1] for m in matches[:limit]]

    def get_entity_info(self, curie: str) -> dict[str, Any] | None:
        """Fetch `{curie, label, name}` for a single entity CURIE across entity tables, or None if absent."""
        existing_nodes = self._existing_node_tables()
        for lbl in self.schema["entity_labels"]:
            if lbl not in existing_nodes:
                continue
            disp_expr = self._display_expr(lbl, "n")
            rows = self._rows(
                f"MATCH (n:{lbl} {{id: $id}}) RETURN n.id AS id, {disp_expr} AS display_name",
                {"id": curie},
            )
            if rows:
                return {"curie": rows[0]["id"], "label": lbl, "name": rows[0]["display_name"] or rows[0]["id"]}
        return None

    def _entity_linked_claim_ids(self, entity_curies: list[str]) -> set[str]:
        """Return Claim IDs linked to ANY of the given entity CURIEs via HAS_SUBJECT or HAS_OBJECT."""
        curie_set = set(entity_curies)
        linked: set[str] = set()
        for r in self._rows(
            "MATCH (c:Claim)-[:HAS_SUBJECT|HAS_OBJECT]->(e) WHERE e.id IN $ids RETURN DISTINCT c.claim_id AS cid",
            {"ids": sorted(curie_set)},
        ):
            linked.add(r["cid"])
        return linked

    def _claim_pub_map(self, claim_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Map each `claim_id` to its linked Publication's `{pmid, pub_year}` via `EXTRACTED_FROM`."""
        if not claim_ids:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for r in self._rows(
            "MATCH (c:Claim)-[:EXTRACTED_FROM]->(p:Publication) "
            "WHERE c.claim_id IN $ids RETURN c.claim_id AS cid, p.pmid AS pmid, p.year AS pub_year",
            {"ids": claim_ids},
        ):
            out[r["cid"]] = {"pmid": r["pmid"], "pub_year": r["pub_year"]}
        return out

    def search_claims(
        self,
        query: str,
        entity_curies: list[str] | None = None,
        min_strength: int | None = None,
        as_of_year: int | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search `Claim` nodes via BM25 FTS (or token fallback) with entity, strength, and `as_of_year` filters."""
        allowed_cids = self._entity_linked_claim_ids(entity_curies) if entity_curies else None
        if allowed_cids is not None and not allowed_cids:
            return []

        q_clean = query.strip()
        candidates: list[dict[str, Any]] = []

        if q_clean and self._has_fts:
            fts_rows = self._rows(
                "CALL QUERY_FTS_INDEX('Claim', 'claim_text_idx', $q) "
                "RETURN node.claim_id AS claim_id, node.claim_text AS claim_text, "
                "node.evidence_strength AS evidence_strength, node.evidence_type AS evidence_type, "
                "node.source_date AS source_date, node.source_year AS source_year, "
                "node.reinforced_by AS reinforced_by, node.contradicted_by AS contradicted_by, "
                "score ORDER BY score DESC LIMIT $k",
                {"q": q_clean, "k": max(limit * 15, 250)},
            )
            for r in fts_rows:
                if allowed_cids is not None and r["claim_id"] not in allowed_cids:
                    continue
                if min_strength is not None and (r["evidence_strength"] or 0) < min_strength:
                    continue
                candidates.append(r)
        else:
            # Fallback substring/token search (or pure entity/strength filter when query is empty)
            tokens = [t.lower() for t in re.split(r"\s+", q_clean) if len(t) >= 2]
            all_rows = self._rows(
                "MATCH (c:Claim) RETURN c.claim_id AS claim_id, c.claim_text AS claim_text, "
                "c.evidence_strength AS evidence_strength, c.evidence_type AS evidence_type, "
                "c.source_date AS source_date, c.source_year AS source_year, "
                "c.reinforced_by AS reinforced_by, c.contradicted_by AS contradicted_by"
            )
            for r in all_rows:
                if allowed_cids is not None and r["claim_id"] not in allowed_cids:
                    continue
                if min_strength is not None and (r["evidence_strength"] or 0) < min_strength:
                    continue
                text_lc = (r["claim_text"] or "").lower()
                if tokens:
                    hits = sum(1 for t in tokens if t in text_lc)
                    if hits == 0:
                        continue
                    r["score"] = float(hits) / len(tokens)
                else:
                    r["score"] = float(r["evidence_strength"] or 0)
                candidates.append(r)
            candidates.sort(key=lambda x: (-x["score"], -(x["evidence_strength"] or 0), x["claim_id"]))

        pub_map = self._claim_pub_map([c["claim_id"] for c in candidates])
        results: list[dict[str, Any]] = []
        for r in candidates:
            pub = pub_map.get(r["claim_id"], {})
            year = _parse_year(r.get("source_year")) or _parse_year(pub.get("pub_year")) or _parse_year(r.get("source_date"))
            if as_of_year is not None and (year is None or year > as_of_year):
                continue
            results.append({
                "claim_id": r["claim_id"],
                "claim_text": r["claim_text"],
                "evidence_strength": r["evidence_strength"],
                "evidence_type": r["evidence_type"],
                "source_pmid": _format_pmid(pub.get("pmid")),
                "source_date": r["source_date"],
                "source_year": year,
                "reinforced_by": list(r["reinforced_by"] or []),
                "contradicted_by": list(r["contradicted_by"] or []),
                "score": round(float(r.get("score", 0.0)), 4),
            })
            if len(results) >= limit:
                break
        return results

    def get_entity_neighborhood(
        self, curie: str, as_of_year: int | None = None, limit: int = 25
    ) -> dict[str, Any]:
        """Return typed Biolink summary edges and linked claims (with optional `as_of_year` cutoff) for `curie`."""
        ent = self.get_entity_info(curie)
        if ent is None:
            return {"found": False, "curie": curie, "summary_edges": [], "linked_claims": []}

        existing_rels = self._existing_rel_tables()
        preds = [p for p in self.schema["bio_predicates"] if p in existing_rels]
        summary_edges: list[dict[str, Any]] = []

        for pred in preds:
            # Outgoing
            for r in self._rows(
                f"MATCH (a {{id: $id}})-[e:{pred}]->(b) "
                f"RETURN label(b) AS olabel, b.id AS oid, e.result_polarity AS polarity, "
                f"e.biolink_predicate AS biolink_predicate, e.claim_ids AS claim_ids, "
                f"e.first_reported AS first_reported, e.approval_date AS approval_date",
                {"id": curie},
            ):
                y = _parse_year(r.get("first_reported")) or _parse_year(r.get("approval_date"))
                if as_of_year is not None and (y is None or y > as_of_year):
                    continue
                other = self.get_entity_info(r["oid"])
                summary_edges.append({
                    "direction": "outgoing",
                    "predicate": pred,
                    "biolink_predicate": r["biolink_predicate"],
                    "result_polarity": r["polarity"] or "positive",
                    "other_curie": r["oid"],
                    "other_label": r["olabel"],
                    "other_name": other["name"] if other else r["oid"],
                    "claim_ids": list(r["claim_ids"] or []),
                    "first_reported": r["first_reported"],
                    "approval_date": r["approval_date"],
                })
            # Incoming
            for r in self._rows(
                f"MATCH (a)-[e:{pred}]->(b {{id: $id}}) "
                f"RETURN label(a) AS slabel, a.id AS sid, e.result_polarity AS polarity, "
                f"e.biolink_predicate AS biolink_predicate, e.claim_ids AS claim_ids, "
                f"e.first_reported AS first_reported, e.approval_date AS approval_date",
                {"id": curie},
            ):
                y = _parse_year(r.get("first_reported")) or _parse_year(r.get("approval_date"))
                if as_of_year is not None and (y is None or y > as_of_year):
                    continue
                other = self.get_entity_info(r["sid"])
                summary_edges.append({
                    "direction": "incoming",
                    "predicate": pred,
                    "biolink_predicate": r["biolink_predicate"],
                    "result_polarity": r["polarity"] or "positive",
                    "other_curie": r["sid"],
                    "other_label": r["slabel"],
                    "other_name": other["name"] if other else r["sid"],
                    "claim_ids": list(r["claim_ids"] or []),
                    "first_reported": r["first_reported"],
                    "approval_date": r["approval_date"],
                })

        summary_edges.sort(key=lambda e: (-len(e["claim_ids"]), e["predicate"], e["other_curie"]))

        # Linked claims via HAS_SUBJECT / HAS_OBJECT + EXTRACTED_FROM
        claim_rows = self._rows(
            "MATCH (c:Claim)-[r:HAS_SUBJECT|HAS_OBJECT]->(e {id: $id}), (c)-[:EXTRACTED_FROM]->(p:Publication) "
            "RETURN c.claim_id AS claim_id, label(r) AS link_type, c.claim_text AS claim_text, "
            "c.evidence_strength AS evidence_strength, c.evidence_type AS evidence_type, "
            "c.source_date AS source_date, c.source_year AS source_year, "
            "c.reinforced_by AS reinforced_by, c.contradicted_by AS contradicted_by, "
            "p.pmid AS pmid, p.year AS pub_year "
            "ORDER BY c.evidence_strength DESC, c.claim_id ASC",
            {"id": curie},
        )
        linked_claims: list[dict[str, Any]] = []
        seen_cids: set[str] = set()
        for r in claim_rows:
            if r["claim_id"] in seen_cids:
                continue
            year = _parse_year(r.get("source_year")) or _parse_year(r.get("pub_year")) or _parse_year(r.get("source_date"))
            if as_of_year is not None and (year is None or year > as_of_year):
                continue
            seen_cids.add(r["claim_id"])
            linked_claims.append({
                "claim_id": r["claim_id"],
                "link_type": r["link_type"],
                "claim_text": r["claim_text"],
                "evidence_strength": r["evidence_strength"],
                "evidence_type": r["evidence_type"],
                "source_pmid": _format_pmid(r["pmid"]),
                "source_date": r["source_date"],
                "source_year": year,
                "reinforced_by": list(r["reinforced_by"] or []),
                "contradicted_by": list(r["contradicted_by"] or []),
            })
            if len(linked_claims) >= limit:
                break

        return {
            "found": True,
            "entity": ent,
            "summary_edges": summary_edges[:limit],
            "total_summary_edges": len(summary_edges),
            "linked_claims": linked_claims,
        }

    def get_bio_adjacency(self) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """Load all entity display metadata and undirected adjacency lists over typed Biolink edges for BFS pathfinding."""
        existing_nodes = self._existing_node_tables()
        existing_rels = self._existing_rel_tables()
        node_info: dict[str, dict[str, Any]] = {}
        for lbl in self.schema["entity_labels"]:
            if lbl not in existing_nodes:
                continue
            disp_expr = self._display_expr(lbl, "n")
            for r in self._rows(f"MATCH (n:{lbl}) RETURN n.id AS id, {disp_expr} AS name"):
                node_info[r["id"]] = {"curie": r["id"], "label": lbl, "name": r["name"] or r["id"]}

        adj: dict[str, list[dict[str, Any]]] = {}
        for pred in self.schema["bio_predicates"]:
            if pred not in existing_rels:
                continue
            for r in self._rows(
                f"MATCH (a)-[e:{pred}]->(b) "
                f"RETURN a.id AS sid, b.id AS oid, e.result_polarity AS polarity, "
                f"e.claim_ids AS claim_ids, e.first_reported AS first_reported"
            ):
                s, o = r["sid"], r["oid"]
                cids = list(r["claim_ids"] or [])
                pol = r["polarity"] or "positive"
                adj.setdefault(s, []).append({
                    "from": s, "to": o, "predicate": pred, "direction": "outgoing",
                    "result_polarity": pol, "claim_ids": cids, "first_reported": r["first_reported"],
                })
                adj.setdefault(o, []).append({
                    "from": o, "to": s, "predicate": pred, "direction": "incoming",
                    "result_polarity": pol, "claim_ids": cids, "first_reported": r["first_reported"],
                })
        return node_info, adj

    def get_counts(self) -> dict[str, Any]:
        """Count nodes per governance label and edges per relationship type in the active `.lbug` database."""
        existing_nodes = self._existing_node_tables()
        existing_rels = self._existing_rel_tables()
        nodes_by_label: dict[str, int] = {}
        for lbl in sorted(set(self.schema["all_node_labels"]) | {"Assertion"}):
            if lbl in existing_nodes:
                n = int(self._single(f"MATCH (n:{lbl}) RETURN count(n)"))
                if n:
                    nodes_by_label[lbl] = n
        edges_by_type: dict[str, int] = {}
        for pred in sorted(set(self.schema["edge_types"]) | {"ASSOCIATED_WITH", "CITES_CLAIM", "SUPERSEDES"}):
            if pred in existing_rels:
                n = int(self._single(f"MATCH ()-[r:{pred}]->() RETURN count(r)"))
                if n:
                    edges_by_type[pred] = n
        return {
            "nodes_by_label": nodes_by_label,
            "edges_by_type": edges_by_type,
            "total_nodes": sum(nodes_by_label.values()),
            "total_edges": sum(edges_by_type.values()),
            "fts_enabled": self._has_fts,
        }

    def run_cypher_readonly(self, query: str, limit: int = 50) -> dict[str, Any]:
        """Validate `query` with `validate_readonly_cypher()` and execute it on the `read_only=True` connection."""
        q = validate_readonly_cypher(query)
        res = self._conn.execute(q)
        cols = res.get_column_names()
        rows_raw = res.get_all()
        truncated = len(rows_raw) > limit
        rows = [dict(zip(cols, r)) for r in rows_raw[:limit]]
        return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated}

    def list_assertions(
        self, verdict: str | None = None, status: str = "accepted", limit: int = 25
    ) -> list[dict[str, Any]]:
        """List Assertion nodes in LadybugDB filtered by optional `verdict` and `status`."""
        if "Assertion" not in self._existing_node_tables():
            return []
        q, params = _build_list_assertions_query(verdict=verdict, status=status)
        return self._rows(q, params)[:limit]

    def get_assertion(self, assertion_id: str) -> dict[str, Any]:
        """Fetch an Assertion and its cited claims + source PMIDs via `CYPHER_ASSERTION_TO_SOURCES`."""
        if "Assertion" not in self._existing_node_tables():
            return {"found": False, "assertion_id": assertion_id, "assertion": None, "evidence_count": 0, "evidence": []}
        rows = self._rows(_CYPHER_GET_ASSERTION, {"assertion_id": assertion_id})
        if not rows:
            return {"found": False, "assertion_id": assertion_id, "assertion": None, "evidence_count": 0, "evidence": []}
        evidence: list[dict[str, Any]] = []
        if "CITES_CLAIM" in self._existing_rel_tables():
            ag = _load_assertion_graph()
            for r in self._rows(ag.CYPHER_ASSERTION_TO_SOURCES, {"assertion_id": assertion_id}):
                evidence.append({
                    "claim_id": r["claim_id"],
                    "role": r["role"],
                    "contribution": r["contribution"],
                    "pmid": _format_pmid(r["pmid"]),
                })
        return {
            "found": True,
            "assertion_id": assertion_id,
            "assertion": rows[0],
            "evidence_count": len(evidence),
            "evidence": evidence,
        }

    def get_assertions_for_entity(self, entity_id: str) -> list[dict[str, Any]]:
        """2-hop lookup from entity CURIE to Assertions via `CYPHER_ASSERTIONS_FOR_ENTITY`."""
        if "Assertion" not in self._existing_node_tables() or "CITES_CLAIM" not in self._existing_rel_tables():
            return []
        ag = _load_assertion_graph()
        return self._rows(ag.CYPHER_ASSERTIONS_FOR_ENTITY, {"entity_id": entity_id})

    def get_dependent_assertions(self, claim_id: str) -> list[dict[str, Any]]:
        """Reverse lookup from Claim ID to dependent Assertions via `CYPHER_DEPENDENT_ASSERTIONS_FOR_CLAIM`."""
        if "Assertion" not in self._existing_node_tables() or "CITES_CLAIM" not in self._existing_rel_tables():
            return []
        ag = _load_assertion_graph()
        return self._rows(ag.CYPHER_DEPENDENT_ASSERTIONS_FOR_CLAIM, {"claim_id": claim_id})

    def close(self) -> None:
        """Close the LadybugDB connection and database handle."""
        self._conn.close()
        self._db.close()


# --------------------------------------------------------------------------------------
# Shared Oracle Service (Pure JSON Tools)
# --------------------------------------------------------------------------------------
class KhepriOracleService:
    """Backend-agnostic read-only Khepri knowledge graph oracle returning deterministic JSON dicts."""

    def __init__(
        self,
        backend: GraphBackend,
        schema: dict[str, Any],
        claims_dir: Path | None = DEFAULT_CLAIMS_DIR,
        root: Path = ROOT,
    ):
        """Initialize the oracle service with a read-only `GraphBackend`, governance schema, and optional claims dir."""
        self.backend = backend
        self.schema = schema
        self.claims_dir = Path(claims_dir) if claims_dir and Path(claims_dir).is_dir() else None
        self.root = Path(root)

    def resolve_entity(
        self,
        query: str,
        label: str | None = None,
        limit: int = 10,
        allow_online_lookup: bool = True,
    ) -> dict[str, Any]:
        """Resolve `query` to canonical entity CURIEs locally, with optional SRI Name Resolver synonym fallback."""
        lim = max(1, min(int(limit), 50))
        if label is not None and label not in self.schema["entity_labels"]:
            return {
                "query": query,
                "label": label,
                "error": f"Unknown entity label {label!r}. Allowed: {self.schema['entity_labels']}",
                "matches": [],
            }
        matches = self.backend.resolve_entity(query=query, label=label, limit=lim)
        if allow_online_lookup and len(matches) < lim and query.strip():
            seen_curies = {m["curie"] for m in matches}
            for cand_curie in sri_name_lookup(query.strip(), limit=10):
                if cand_curie in seen_curies:
                    continue
                info = self.backend.get_entity_info(cand_curie)
                if info is None:
                    continue
                if label is not None and info["label"] != label:
                    continue
                seen_curies.add(cand_curie)
                matches.append({
                    "curie": info["curie"],
                    "label": info["label"],
                    "name": info["name"],
                    "match_score": 75,
                    "resolved_via": "sri_name_resolver",
                })
                if len(matches) >= lim:
                    break
        return {"query": query, "label": label, "count": len(matches), "matches": matches}

    def search_claims(
        self,
        query: str,
        entity_curies: list[str] | None = None,
        min_strength: int | None = None,
        as_of_year: int | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search accepted claims and enrich each match with its verbatim `source_quote` when `claims_dir` is available."""
        lim = max(1, min(int(limit), 100))
        rows = self.backend.search_claims(
            query=query,
            entity_curies=entity_curies,
            min_strength=min_strength,
            as_of_year=as_of_year,
            limit=lim,
        )
        for r in rows:
            r.update(_source_metadata(self.claims_dir, r["claim_id"]))
        return {
            "query": query,
            "filters": {
                "entity_curies": entity_curies,
                "min_strength": min_strength,
                "as_of_year": as_of_year,
            },
            "count": len(rows),
            "claims": rows,
        }

    def get_entity_neighborhood(
        self, curie: str, as_of_year: int | None = None, limit: int = 25
    ) -> dict[str, Any]:
        """Return typed Biolink summary edges and quote-enriched linked claims for `curie`."""
        lim = max(1, min(int(limit), 100))
        res = self.backend.get_entity_neighborhood(curie=curie, as_of_year=as_of_year, limit=lim)
        for c in res.get("linked_claims", []):
            c.update(_source_metadata(self.claims_dir, c["claim_id"]))
        res["as_of_year"] = as_of_year
        return res

    def find_paths(
        self,
        source_curie: str,
        target_curie: str,
        max_hops: int = 3,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Run bounded simple-path BFS (`max_hops` clamped to 1..4) over Biolink edges, returning hop-level `claim_ids`."""
        hops = max(1, min(int(max_hops), 4))
        lim = max(1, min(int(limit), 50))
        if source_curie == target_curie:
            return {
                "source_curie": source_curie,
                "target_curie": target_curie,
                "max_hops": hops,
                "count": 0,
                "paths": [],
            }

        node_info, adj = self.backend.get_bio_adjacency()
        if source_curie not in node_info or target_curie not in node_info:
            return {
                "source_curie": source_curie,
                "target_curie": target_curie,
                "max_hops": hops,
                "count": 0,
                "paths": [],
                "missing": [c for c in (source_curie, target_curie) if c not in node_info],
            }

        found_paths: list[dict[str, Any]] = []
        queue: deque[tuple[str, list[str], list[dict[str, Any]]]] = deque([(source_curie, [source_curie], [])])

        while queue and len(found_paths) < lim:
            curr, visited, edge_seq = queue.popleft()
            if len(edge_seq) >= hops:
                continue
            # Prefer higher-support edges first for deterministic, informative paths
            neighbors = sorted(
                adj.get(curr, []),
                key=lambda e: (-len(e["claim_ids"]), e["predicate"], e["to"]),
            )
            for edge in neighbors:
                nxt = edge["to"]
                if nxt in visited:
                    continue
                step = {
                    "from_curie": edge["from"],
                    "from_name": node_info.get(edge["from"], {}).get("name", edge["from"]),
                    "predicate": edge["predicate"],
                    "direction": edge["direction"],
                    "result_polarity": edge["result_polarity"],
                    "to_curie": nxt,
                    "to_name": node_info.get(nxt, {}).get("name", nxt),
                    "claim_ids": edge["claim_ids"],
                    "first_reported": edge["first_reported"],
                }
                new_edges = [*edge_seq, step]
                new_visited = [*visited, nxt]
                if nxt == target_curie:
                    found_paths.append({"hops": len(new_edges), "nodes": new_visited, "steps": new_edges})
                    if len(found_paths) >= lim:
                        break
                elif len(new_edges) < hops:
                    queue.append((nxt, new_visited, new_edges))

        return {
            "source_curie": source_curie,
            "target_curie": target_curie,
            "max_hops": hops,
            "count": len(found_paths),
            "paths": found_paths,
        }

    def get_schema(self) -> dict[str, Any]:
        """Return governance node labels, Biolink edge definitions, `Claim` properties, and live graph counts."""
        counts = self.backend.get_counts()
        return {
            "backend": self.backend.backend_name,
            "node_labels": self.schema["all_node_labels"],
            "entity_labels": self.schema["entity_labels"],
            "bio_predicates": self.schema["bio_predicates"],
            "edge_types": {
                pred: {
                    "from": spec.get("from", []),
                    "to": spec.get("to", []),
                    "biolink_predicate": spec.get("biolink_predicate"),
                }
                for pred, spec in self.schema["edge_types"].items()
            },
            "claim_properties": self.schema["claim_properties"],
            "live_counts": counts,
        }

    def run_cypher_readonly(self, query: str, limit: int = 50) -> dict[str, Any]:
        """Run a validated read-only Cypher query with `limit` clamped to `1..200`."""
        lim = max(1, min(int(limit), 200))
        return self.backend.run_cypher_readonly(query=query, limit=lim)

    def list_assertions(
        self, verdict: str | None = None, status: str = "accepted", limit: int = 25
    ) -> dict[str, Any]:
        """List Assertions filtered by optional `verdict` and `status` (`limit` clamped to `1..100`)."""
        lim = max(1, min(int(limit), 100))
        rows = self.backend.list_assertions(verdict=verdict, status=status, limit=lim)
        return {
            "filters": {"verdict": verdict, "status": status},
            "count": len(rows),
            "assertions": rows,
        }

    def get_assertion(self, assertion_id: str) -> dict[str, Any]:
        """Return one Assertion's properties plus cited claims (`role`, `contribution`, `pmid`)."""
        return self.backend.get_assertion(assertion_id=assertion_id)

    def get_assertions_for_entity(self, entity_id: str) -> dict[str, Any]:
        """Return Assertions linked to `entity_id` via 2-hop CITES_CLAIM -> HAS_SUBJECT|HAS_OBJECT."""
        rows = self.backend.get_assertions_for_entity(entity_id=entity_id)
        return {
            "entity_id": entity_id,
            "count": len(rows),
            "assertion_ids": sorted({r["assertion_id"] for r in rows}),
            "assertions": rows,
        }

    def get_dependent_assertions(self, claim_id: str) -> dict[str, Any]:
        """Reverse lookup: return Assertions citing `claim_id`."""
        rows = self.backend.get_dependent_assertions(claim_id=claim_id)
        return {
            "claim_id": claim_id,
            "count": len(rows),
            "assertions": rows,
        }

    def search_claims_rrf(
        self,
        query: str,
        entities: list[str] | None = None,
        rev: str = "HEAD",
        limit: int = 25,
    ) -> dict[str, Any]:
        """Run H8 fused lexical + semantic + graph PPR + entity/sibling RRF search via `group_claims.search()`."""
        lim = max(1, min(int(limit), 100))
        gc = _load_group_claims()
        explicit = list(entities or [])
        if not gc.tokens(query):
            return {
                "query": query,
                "entities": explicit,
                "rev": rev,
                "revision": None,
                "total": 0,
                "count": 0,
                "grounded_entities": [],
                "grounding_gaps": [],
                "claims": [],
            }
        commit, records = gc.load(rev, root=self.root)
        corpus = gc.Corpus(records)
        found, signals = gc.search(
            corpus,
            query,
            commit,
            explicit_entities=tuple(explicit),
            root=self.root,
        )
        page = found[:lim]
        return {
            "query": query,
            "entities": explicit,
            "rev": rev,
            "revision": commit,
            "total": len(found),
            "count": len(page),
            "grounded_entities": signals.get("grounded_entities", []),
            "grounding_gaps": signals.get("grounding_gaps", [])[:50],
            "claims": [
                {
                    "claim_id": cid,
                    "paper": corpus.paper(cid),
                    "why": why,
                    "claim_text": corpus.records[cid].get("claim_text"),
                }
                for cid, why in page
            ],
        }


# --------------------------------------------------------------------------------------
# FastMCP Server Registration
# --------------------------------------------------------------------------------------
def create_mcp_server(service: KhepriOracleService):
    """Build and return a FastMCP server exposing all 11 read-only Khepri oracle tools."""
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise RuntimeError(
            "mcp is not installed. Run with:\n"
            "  uv run --extra mcp khepri mcp"
        ) from exc

    mcp = FastMCP("khepri-oracle")

    @mcp.tool()
    def resolve_entity(
        query: str,
        label: str | None = None,
        limit: int = 10,
        allow_online_lookup: bool = True,
    ) -> dict[str, Any]:
        """Resolve a free-text name, brand/code synonym (e.g. 'Koselugo', 'AZD6244', 'pNF'), or CURIE to canonical graph entities."""
        return service.resolve_entity(
            query=query,
            label=label,
            limit=limit,
            allow_online_lookup=allow_online_lookup,
        )

    @mcp.tool()
    def search_claims(
        query: str,
        entity_curies: list[str] | None = None,
        min_strength: int | None = None,
        as_of_year: int | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search claims by BM25, entity, min_strength (1-5) and as_of_year. Returns assay when recorded, evidence_type, evidence_strength and source_quote."""
        return service.search_claims(
            query=query,
            entity_curies=entity_curies,
            min_strength=min_strength,
            as_of_year=as_of_year,
            limit=limit,
        )

    @mcp.tool()
    def get_entity_neighborhood(curie: str, as_of_year: int | None = None, limit: int = 25) -> dict[str, Any]:
        """Return typed Biolink summary edges and linked claims with provenance for a canonical entity CURIE."""
        return service.get_entity_neighborhood(curie=curie, as_of_year=as_of_year, limit=limit)

    @mcp.tool()
    def find_paths(
        source_curie: str,
        target_curie: str,
        max_hops: int = 3,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Find bounded multi-hop biological paths (max_hops clamped to 1..4) between two entity CURIEs with supporting claim_ids per hop."""
        return service.find_paths(
            source_curie=source_curie,
            target_curie=target_curie,
            max_hops=max_hops,
            limit=limit,
        )

    @mcp.tool()
    def get_schema() -> dict[str, Any]:
        """Return dynamic governance node labels, Biolink edge types, Claim properties, and live graph counts."""
        return service.get_schema()

    @mcp.tool()
    def run_cypher_readonly(query: str, limit: int = 50) -> dict[str, Any]:
        """Execute a strictly read-only Cypher query against the active graph backend with a row cap (rejects all write/DDL clauses)."""
        return service.run_cypher_readonly(query=query, limit=limit)

    @mcp.tool()
    def list_assertions(
        verdict: str | None = None,
        status: str = "accepted",
        limit: int = 25,
    ) -> dict[str, Any]:
        """List curated Assertions filtered by optional verdict and status."""
        return service.list_assertions(verdict=verdict, status=status, limit=limit)

    @mcp.tool()
    def get_assertion(assertion_id: str) -> dict[str, Any]:
        """Return one Assertion's properties plus its cited claims with role, contribution, and source PMID."""
        return service.get_assertion(assertion_id=assertion_id)

    @mcp.tool()
    def get_assertions_for_entity(entity_id: str) -> dict[str, Any]:
        """Return Assertions linked to an entity CURIE via 2-hop CITES_CLAIM -> HAS_SUBJECT|HAS_OBJECT (covers claim-only claims)."""
        return service.get_assertions_for_entity(entity_id=entity_id)

    @mcp.tool()
    def get_dependent_assertions(claim_id: str) -> dict[str, Any]:
        """Reverse lookup: return all Assertions that cite a given Claim ID."""
        return service.get_dependent_assertions(claim_id=claim_id)

    @mcp.tool()
    def search_claims_rrf(
        query: str,
        entities: list[str] | None = None,
        rev: str = "HEAD",
        limit: int = 25,
    ) -> dict[str, Any]:
        """Search accepted claims with H8 fused lexical + semantic + graph PPR + grounded entity/sibling RRF retrieval."""
        return service.search_claims_rrf(query=query, entities=entities, rev=rev, limit=limit)

    return mcp


def build_service(
    *,
    db: Path = DEFAULT_DB,
    root: Path = ROOT,
    claims_dir: Path | None = DEFAULT_CLAIMS_DIR,
) -> KhepriOracleService:
    """Construct a read-only `KhepriOracleService` bound to `LadybugBackend`."""
    schema = load_governance_schema(root=root)
    adapter: GraphBackend = LadybugBackend(db_path=db, schema=schema)
    return KhepriOracleService(backend=adapter, schema=schema, claims_dir=claims_dir, root=root)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: parse flags, initialize the read-only LadybugDB oracle backend, and serve over MCP."""
    ap = argparse.ArgumentParser(prog="khepri mcp", description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", type=Path, default=None, help="Repository root containing khepri.yaml")
    ap.add_argument("--db", type=Path, default=None, help="Path to .lbug database (default: knowledge-graph/<slug>.lbug)")
    ap.add_argument("--claims-dir", type=Path, default=None, help="Path to accepted claims directory for source_quote enrichment")
    ap.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="MCP transport protocol (default: stdio)",
    )
    args = ap.parse_args(argv)

    root = args.repo_root.resolve() if args.repo_root else find_repo_root()
    slug = load_config(root).project.slug
    db_path = args.db or (root / "knowledge-graph" / f"{slug}.lbug")
    claims_dir = args.claims_dir or (root / "claims" / "accepted")

    service = build_service(db=db_path, root=root, claims_dir=claims_dir)
    mcp = create_mcp_server(service)
    try:
        mcp.run(transport=args.transport)
    finally:
        service.backend.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
