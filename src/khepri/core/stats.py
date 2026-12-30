"""Update README.md live KPI stats blocks and regenerate claims/provenance.csv.

Sources of truth:
  - Accepted/pending claim counts: filesystem (claims/accepted/*.json, claims/pending/*.json)
  - Unique triples: distinct (subject_id, predicate, object_id, result_polarity) edges across
    accepted claims that carry a non-null semantic_triple (matches the graph builder)
  - Papers processed: unique source_pmid / source_doi values across ALL claim files, optionally
    with a rough share of all disease PubMed papers (NCBI esearch count of `disease.pubmed_query`,
    cached in literature/pubmed_total.json)
  - Knowledge graph counts (`<!-- GRAPH_STATS_START -->` block): computed from
    graph_builder.load_inputs(validate=False) + make_plan() merged with knowledge-graph/seeds/0*.cypher,
    so they need no database and match both the Neo4j and LadybugDB builds
  - Provenance: claims/provenance.csv maps each paper to the accepted claims it generated
"""
from __future__ import annotations

import sys

import csv
import json
import os
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

STATS_START, STATS_END = "<!-- STATS_START -->", "<!-- STATS_END -->"
GRAPH_STATS_START, GRAPH_STATS_END = "<!-- GRAPH_STATS_START -->", "<!-- GRAPH_STATS_END -->"
ASSERTION_STATS_START, ASSERTION_STATS_END = "<!-- ASSERTION_STATS_START -->", "<!-- ASSERTION_STATS_END -->"
ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_TOTAL_CACHE = Path("literature") / "pubmed_total.json"
PUBMED_TOTAL_MAX_AGE_DAYS = 30

_SEED_NODE_RE = re.compile(r"MERGE\s+\((\w+):(\w+)\s*\{\s*id\s*:\s*'([^']+)'\s*\}\)")
_SEED_NAME_RE = re.compile(r"\b\w+\.(?:name|symbol)\s*=\s*'([^']+)'")
_SEED_EDGE_RE = re.compile(
    r"MATCH\s+\(\w+:(\w+)\s*\{\s*id\s*:\s*'([^']+)'\s*\}\)\s*,\s*"
    r"\(\w+:(\w+)\s*\{\s*id\s*:\s*'([^']+)'\s*\}\)\s*"
    r"MERGE\s+\(\w+\)-\[(?:\w+)?:(\w+)(?:\s*\{([^}]*)\})?\]->\(\w+\)",
    re.DOTALL,
)
_POLARITY_RE = re.compile(r"result_polarity\s*:\s*'([^']+)'")


def load_all_claims(repo_root: Path) -> list[dict[str, Any]]:
    """Load every claim JSON from claims/{accepted,pending,rejected}."""
    claims: list[dict[str, Any]] = []
    for folder in ("accepted", "pending", "rejected"):
        directory = repo_root / "claims" / folder
        if not directory.is_dir():
            continue
        for f in sorted(directory.glob("*.json")):
            try:
                claims.append(json.loads(f.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                continue
    return claims


def count_json(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    return sum(1 for _ in directory.glob("*.json"))


def build_provenance(claims: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Return sorted rows for ACCEPTED claims only: (source_pmid, source_doi, claim_id)."""
    rows = [
        (
            c.get("source_pmid") or "",
            c.get("source_doi") or "",
            c.get("claim_id", ""),
        )
        for c in claims
        if c.get("status") == "accepted"
    ]
    return sorted(rows, key=lambda r: (r[0] or r[1], r[2]))


def unique_papers(claims: list[dict[str, Any]]) -> int:
    """Count distinct papers with at least one claim file, by PMID (preferred) or DOI."""
    seen = {c.get("source_pmid") or c.get("source_doi") for c in claims}
    seen.discard(None)
    seen.discard("")
    return len(seen)


def unique_triples(claims: list[dict[str, Any]]) -> int:
    """Count distinct (subject_id, predicate, object_id, polarity) triples across accepted claims."""
    seen: set[tuple[str, str, str, str]] = set()
    for c in claims:
        if c.get("status") != "accepted":
            continue
        t = c.get("semantic_triple")
        if not isinstance(t, dict):
            continue
        subj = t.get("subject_id")
        pred = t.get("predicate")
        obj = t.get("object_id")
        if subj and pred and obj:
            pol = t.get("result_polarity") or "positive"
            seen.add((subj, pred, obj, pol))
    return len(seen)


def write_provenance(rows: list[tuple[str, str, str]], provenance_csv: Path) -> None:
    provenance_csv.parent.mkdir(parents=True, exist_ok=True)
    with provenance_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["source_pmid", "source_doi", "claim_id"])
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# Estimated share of all disease PubMed papers
# ---------------------------------------------------------------------------
def disease_pubmed_query(cfg: Any) -> str:
    """The PubMed query defining the disease literature (`disease.pubmed_query`, else MeSH OR text)."""
    query = (getattr(cfg.disease, "pubmed_query", "") or "").strip()
    if query:
        return query
    name = cfg.disease.name.strip()
    return f'"{name}"[MeSH Terms] OR "{name}"'


def fetch_pubmed_count(query: str, *, tool: str = "khepri-kb", email: str = "", timeout: float = 30.0) -> int:
    """Return the NCBI E-utilities esearch hit count for `query` (raises on network/parse errors)."""
    import requests

    params: dict[str, str] = {"db": "pubmed", "term": query, "retmax": "0", "retmode": "json", "tool": tool}
    if email:
        params["email"] = email
    if os.environ.get("NCBI_API_KEY"):
        params["api_key"] = os.environ["NCBI_API_KEY"]
    resp = requests.get(ESEARCH_URL, params=params, timeout=timeout)
    resp.raise_for_status()
    return int(resp.json()["esearchresult"]["count"])


def pubmed_total(
    repo_root: Path,
    cfg: Any,
    *,
    fetch: bool = True,
    max_age_days: int = PUBMED_TOTAL_MAX_AGE_DAYS,
    today: date | None = None,
) -> int | None:
    """Total disease PubMed papers, cached in literature/pubmed_total.json.

    The cache is reused while its query matches and it is younger than `max_age_days`. With
    `fetch=False`, or when esearch fails, a cached count for the same query (of any age) is returned,
    else None (the README then shows the plain paper count).
    """
    query = disease_pubmed_query(cfg)
    cache_path = repo_root / PUBMED_TOTAL_CACHE
    today = today or datetime.now(timezone.utc).date()
    cached: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cached = {}
    same_query = cached.get("query") == query and isinstance(cached.get("count"), int)
    if same_query:
        try:
            age = (today - date.fromisoformat(str(cached.get("fetched")))).days
        except ValueError:
            age = max_age_days + 1
        if age <= max_age_days or not fetch:
            return int(cached["count"])
    if not fetch:
        return None
    try:
        count = fetch_pubmed_count(query, tool=cfg.project.slug, email=cfg.project.pi_email)
    except Exception:  # noqa: BLE001 - an NCBI outage must never block the stats update
        return int(cached["count"]) if same_query else None
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"query": query, "count": count, "fetched": today.isoformat()}, indent=2) + "\n",
        encoding="utf-8",
    )
    return count


def format_papers_processed(papers: int, estimated_total: int | None) -> str:
    """Format the README Papers processed cell with a rough % of all disease PubMed papers."""
    if not estimated_total or estimated_total <= 0:
        return str(papers)
    return f"{papers} (~{100.0 * papers / estimated_total:.1f}%)"


# ---------------------------------------------------------------------------
# Knowledge graph stats (files only; no database)
# ---------------------------------------------------------------------------
def parse_seed_graph(seed_files: list[Path], entity_labels: set[str]) -> dict[str, Any]:
    """Extract seed entity nodes, human-readable names, and entity-to-entity edges from 0*.cypher."""
    from khepri.core.graph_builder import split_statements

    entities: dict[str, str] = {}
    names: dict[str, str] = {}
    edges: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for sf in seed_files:
        for st in split_statements(sf):
            m_node = _SEED_NODE_RE.search(st)
            if m_node:
                _var, label, ident = m_node.groups()
                if label in entity_labels:
                    entities[ident] = label
                    m_name = _SEED_NAME_RE.search(st)
                    if m_name:
                        names[ident] = m_name.group(1)
                continue
            m_edge = _SEED_EDGE_RE.search(st)
            if m_edge:
                sl, sid, ol, oid, pred, prop_str = m_edge.groups()
                if sl in entity_labels and ol in entity_labels:
                    m_pol = _POLARITY_RE.search(prop_str or "")
                    pol = m_pol.group(1) if m_pol else "positive"
                    edges[(sid, pred, oid, pol)] = {
                        "subject": sid,
                        "predicate": pred,
                        "object": oid,
                        "polarity": pol,
                        "slabel": sl,
                        "olabel": ol,
                        "claim_ids": [],
                        "source": "seed",
                    }
    return {"entities": entities, "names": names, "edges": edges}


def has_graph_inputs(repo_root: Path) -> bool:
    specs = repo_root / "scientific-governance" / "scientific-claim-rules"
    return (specs / "node_schemas.yaml").is_file() and (specs / "edge_constraints.yaml").is_file()


def compute_graph_stats(repo_root: Path) -> dict[str, Any]:
    """Exact knowledge graph node/edge counts and biological network data from files alone."""
    from khepri.core.graph_builder import load_inputs, make_plan

    plan = make_plan(load_inputs(repo_root, validate=False))
    seed = parse_seed_graph(plan["seed_files"], plan["entity_labels"])

    all_entities: dict[str, str] = dict(seed["entities"])
    all_entities.update(plan["entities"])
    # Seed names take precedence over knowledge-graph/seeds/entity_names.csv
    all_names: dict[str, str] = dict(plan["names"])
    all_names.update(seed["names"])

    bio_edges_map: dict[tuple[str, str, str, str], dict[str, Any]] = dict(seed["edges"])
    for e in plan["edges"]:
        key = (e["subject"], e["predicate"], e["object"], e["polarity"])
        bio_edges_map[key] = {
            "subject": e["subject"],
            "predicate": e["predicate"],
            "object": e["object"],
            "polarity": e["polarity"],
            "slabel": e["slabel"],
            "olabel": e["olabel"],
            "claim_ids": list(e["claim_ids"]),
            "source": "claim+seed" if key in seed["edges"] else "claim",
        }
    bio_edges = list(bio_edges_map.values())

    n_claims = len(plan["claims"])
    n_pubs = len(plan["publications"])
    n_entities = len(all_entities)
    n_entity_links = sum(len(c["links"]) for c in plan["claims"])
    n_bio_edges = len(bio_edges)

    nodes_by_label = Counter(all_entities.values())
    if n_claims:
        nodes_by_label["Claim"] = n_claims
    if n_pubs:
        nodes_by_label["Publication"] = n_pubs

    return {
        "total_nodes": n_entities + n_claims + n_pubs,
        "biological_entities": n_entities,
        "claims": n_claims,
        "publications": n_pubs,
        "total_edges": n_bio_edges + n_entity_links + n_claims,
        "typed_biological_edges": n_bio_edges,
        "entity_links": n_entity_links,
        "nodes_by_label": dict(nodes_by_label),
        "edges_by_predicate": dict(Counter(e["predicate"] for e in bio_edges)),
        "entities": all_entities,
        "names": all_names,
        "bio_edges": bio_edges,
    }


GRAPH_SUMMARY_KEYS = (
    "total_nodes",
    "biological_entities",
    "claims",
    "publications",
    "total_edges",
    "typed_biological_edges",
    "entity_links",
    "nodes_by_label",
    "edges_by_predicate",
)


# ---------------------------------------------------------------------------
# README blocks
# ---------------------------------------------------------------------------
def build_stats_block(
    accepted: int,
    triples: int,
    pending: int,
    papers: int,
    updated: str,
    pubmed_total: int | None = None,
) -> str:
    return (
        f"{STATS_START}\n"
        "| 🧬 Accepted claims | 🔗 Unique triples | ⏳ Pending claims | 📄 Papers processed | 🕐 Updated |\n"
        "|:-----------------:|:-----------------:|:-----------------:|:-------------------:|:----------:|\n"
        f"| {accepted} | {triples} | {pending} | {format_papers_processed(papers, pubmed_total)} | {updated} |\n"
        f"{STATS_END}"
    )


def build_graph_stats_block(graph_stats: dict[str, Any]) -> str:
    return "\n".join(
        [
            GRAPH_STATS_START,
            "| 🕸️ Total nodes | 🧪 Biological entities | 🔀 Total edges | 🧭 Typed biological edges | 🔖 Entity links |",
            "|:--------------:|:----------------------:|:--------------:|:-------------------------:|:---------------:|",
            (
                f"| {graph_stats['total_nodes']} "
                f"| {graph_stats['biological_entities']} "
                f"| {graph_stats['total_edges']} "
                f"| {graph_stats['typed_biological_edges']} "
                f"| {graph_stats['entity_links']} |"
            ),
            GRAPH_STATS_END,
        ]
    )


def collect_assertion_stats(repo_root: Path) -> dict[str, Any]:
    """Count accepted Assertions by verdict, pending/rejected Assertions, and mined questions."""
    verdicts = ("established", "supported", "conflicting", "refuted", "insufficient")
    counts = {v: 0 for v in verdicts}
    acc_dir = repo_root / "assertions" / "accepted"
    if acc_dir.is_dir():
        for f in acc_dir.rglob("A*.json"):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if rec.get("status") == "accepted":
                v = rec.get("verdict")
                if v in counts:
                    counts[v] += 1
    pending_dir = repo_root / "assertions" / "pending"
    pending = sum(1 for _ in pending_dir.glob("pending_*.json")) if pending_dir.is_dir() else 0
    rejected_dir = repo_root / "assertions" / "rejected"
    rejected = sum(1 for _ in rejected_dir.glob("AR*.json")) if rejected_dir.is_dir() else 0

    question_papers = 0
    mined_csv = repo_root / "questions" / "mined_papers.csv"
    if mined_csv.is_file():
        try:
            with mined_csv.open(encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                pmids = {r.get("pmid", "").strip() for r in reader if (r.get("pmid") or "").strip()}
                question_papers = len(pmids)
        except OSError:
            question_papers = 0

    q_total = q_ready = q_raw = 0
    backlog = repo_root / "questions" / "backlog.jsonl"
    if backlog.is_file():
        try:
            for line in backlog.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if not isinstance(rec, dict):
                    continue
                q_total += 1
                st = rec.get("status")
                if st == "ready":
                    q_ready += 1
                elif st == "raw":
                    q_raw += 1
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "accepted": sum(counts.values()),
        **counts,
        "pending": pending,
        "rejected": rejected,
        "question_papers": question_papers,
        "questions_total": q_total,
        "questions_ready": q_ready,
        "questions_raw": q_raw,
    }


def build_assertion_stats_block(astats: dict[str, Any]) -> str:
    q_cell = f"{astats.get('questions_total', 0)} ({astats.get('questions_ready', 0)} / {astats.get('questions_raw', 0)})"
    return "\n".join([
        ASSERTION_STATS_START,
        "#### Questions & Assertions",
        "",
        "| 📚 Papers Mined | ❓ Questions (ready / raw) | ✅ Accepted Assertions | ⏳ Pending Assertions | 🚫 Rejected Assertions |",
        "|:---------------:|:--------------------------:|:----------------------:|:---------------------:|:----------------------:|",
        f"| {astats.get('question_papers', 0)} | {q_cell} | {astats['accepted']} | {astats['pending']} | {astats.get('rejected', 0)} |",
        "",
        "#### Assertion Verdicts",
        "",
        "| ✅ Established | 📈 Supported | ⚖️ Conflicting | ❌ Refuted | 🔍 Insufficient (Gaps) | 📊 Total |",
        "|:--------------:|:------------:|:--------------:|:----------:|:----------------------:|:--------:|",
        f"| {astats['established']} | {astats['supported']} | {astats['conflicting']} | {astats['refuted']} | {astats['insufficient']} | {astats['accepted']} |",
        ASSERTION_STATS_END,
    ])


def collect_stats(
    repo_root: Path,
    cfg: Any = None,
    *,
    fetch: bool = True,
    include_graph: bool = True,
) -> dict[str, Any]:
    """Compute live KPI counts for a Khepri-KB repository.

    Read-only except for the literature/pubmed_total.json cache, which is refreshed only when `cfg`
    is given and `fetch` is true.
    """
    claims = load_all_claims(repo_root)
    accepted = count_json(repo_root / "claims" / "accepted")
    triples = unique_triples(claims)
    pending = count_json(repo_root / "claims" / "pending")
    rejected = count_json(repo_root / "claims" / "rejected")
    papers = unique_papers(claims)
    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d UTC")
    stats: dict[str, Any] = {
        "accepted": accepted,
        "unique_triples": triples,
        "triples": triples,
        "pending": pending,
        "rejected": rejected,
        "papers": papers,
        "assertions": collect_assertion_stats(repo_root),
        "updated": updated,
    }
    if cfg is not None:
        total = pubmed_total(repo_root, cfg, fetch=fetch)
        stats["pubmed_query"] = disease_pubmed_query(cfg)
        stats["pubmed_total"] = total
        stats["papers_pct_of_pubmed"] = round(100.0 * papers / total, 2) if total else None
    if include_graph and has_graph_inputs(repo_root):
        from khepri.core.graph_builder import BuildError

        try:
            g = compute_graph_stats(repo_root)
        except BuildError as exc:
            problems = str(exc).splitlines()
            print(f"WARNING: graph stats skipped: the graph plan has {len(problems)} problem(s) "
                  f"(first: {problems[0] if problems else '?'}). Run `khepri build-graph` for the full list.",
                  file=sys.stderr)
            stats["graph_error"] = f"{len(problems)} problem(s) in the graph plan"
        else:
            stats["graph"] = {k: g[k] for k in GRAPH_SUMMARY_KEYS}
    return stats


def update_repo_stats(repo_root: Path, cfg: Any = None, *, fetch: bool = True) -> dict[str, Any]:
    """Recompute stats, rewrite claims/provenance.csv, and update README.md stats blocks.

    The claim KPI block (`<!-- STATS_START -->`) is required. The knowledge graph block
    (`<!-- GRAPH_STATS_START -->`) is refreshed when present. The "% of all disease PubMed papers"
    suffix is added when `cfg` is given and a PubMed total is available (cached or fetched).
    """
    readme = repo_root / "README.md"
    text = readme.read_text(encoding="utf-8")
    if STATS_START not in text or STATS_END not in text:
        raise ValueError(f"{readme} missing {STATS_START} / {STATS_END} anchors")
    has_graph_block = GRAPH_STATS_START in text and GRAPH_STATS_END in text
    has_assertion_block = ASSERTION_STATS_START in text and ASSERTION_STATS_END in text

    claims = load_all_claims(repo_root)
    provenance = build_provenance(claims)
    prov_path = repo_root / "claims" / "provenance.csv"
    write_provenance(provenance, prov_path)

    stats = collect_stats(repo_root, cfg, fetch=fetch, include_graph=has_graph_block)
    new_text = re.sub(
        rf"{re.escape(STATS_START)}.*?{re.escape(STATS_END)}",
        lambda _m: build_stats_block(
            stats["accepted"],
            stats["unique_triples"],
            stats["pending"],
            stats["papers"],
            stats["updated"],
            stats.get("pubmed_total"),
        ),
        text,
        flags=re.DOTALL,
    )
    if "graph" in stats:
        new_text = re.sub(
            rf"{re.escape(GRAPH_STATS_START)}.*?{re.escape(GRAPH_STATS_END)}",
            lambda _m: build_graph_stats_block(stats["graph"]),
            new_text,
            flags=re.DOTALL,
        )
    if has_assertion_block and "assertions" in stats:
        new_text = re.sub(
            rf"{re.escape(ASSERTION_STATS_START)}.*?{re.escape(ASSERTION_STATS_END)}",
            lambda _m: build_assertion_stats_block(stats["assertions"]),
            new_text,
            flags=re.DOTALL,
        )
    readme.write_text(new_text, encoding="utf-8")
    return {
        **stats,
        "provenance_rows": len(provenance),
        "provenance_csv": str(prov_path),
    }


update_readme_stats = update_repo_stats
