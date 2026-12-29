"""Deterministic LadybugDB (embedded, single-file ``.lbug``) knowledge graph builder.

LadybugDB is an alternative graph backend to Neo4j (``graph.backend: ladybug`` in khepri.yaml).
It is built from exactly the same canonical sources as the Neo4j graph, through the same
``load_inputs()`` / ``make_plan()`` code path in :mod:`khepri.core.graph_builder`:

* ``claims/accepted/*.json`` (validated unless ``validate=False``),
* ``knowledge-graph/seeds/0*.cypher`` (Neo4j-only syntax adapted, see :func:`adapt_seed_statement`),
* ``knowledge-graph/seeds/entity_names.csv``,
* ``scientific-governance/scientific-claim-rules/node_schemas.yaml`` and ``edge_constraints.yaml``.

LadybugDB has a strict schema, so the layout is derived from the governance specs: one node table per
label in ``node_schemas.yaml`` (plus ``Counter``) and one relationship table (or table group) per edge
type in ``edge_constraints.yaml``. Labels and relationship types are the same as in Neo4j, so Cypher
queries written for the Neo4j graph keep working.

Every build happens in a temporary directory and runs the same verification checks as the Neo4j
builder's ``verify_graph()``. A dry run (default) discards the build; ``apply=True`` swaps it into place
with ``os.replace`` only when every check passes; ``check=True`` compares an existing file against a
fresh build without writing anything. The builder never connects to Neo4j, never edits claim, seed or
governance files and never touches GitHub.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from khepri.core.graph_builder import (
    LINK_TYPES,
    STALE_NODE_PROPS,
    BuildError,
    _name_key,
    load_inputs,
    make_plan,
    split_statements,
)

INSTALL_HINT = "uv sync --extra ladybug"

# Relationship types written by the builder that carry no properties (mirrors the Neo4j builder,
# which defaults result_polarity on every other relationship type).
PROPLESS_RELS = (*LINK_TYPES, "EXTRACTED_FROM")
# Relationship properties always available on entity / claim-to-claim relationship tables.
CORE_EDGE_COLS = {
    "result_polarity": "STRING",
    "biolink_predicate": "STRING",
    "claim_ids": "STRING[]",
    "first_reported": "STRING",
}
# Column types for well-known properties that seeds may set before any claim value is observed.
# Anything else is typed from claims/schema.json or from the values in the plan, default STRING.
DEFAULT_PROP_TYPES = {
    "molecular_weight_kda": "DOUBLE",
    "enrollment": "INT64",
    "year_start": "INT64",
    "year": "INT64",
    "evidence_strength": "INT64",
    "source_year": "INT64",
    "reinforced_by": "STRING[]",
    "contradicted_by": "STRING[]",
    "claim_ids": "STRING[]",
    "opposing_claim_count": "INT64",
}
JSON_SCHEMA_TYPES = {
    "integer": "INT64",
    "number": "DOUBLE",
    "boolean": "BOOLEAN",
    "array": "STRING[]",
    "string": "STRING",
}
_INTERNAL_KEYS = {"_ID", "_LABEL", "_SRC", "_DST"}
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_REMOVE_RE = re.compile(
    r"\bREMOVE\s+((?:[A-Za-z_]\w*\.[A-Za-z_]\w*)(?:\s*,\s*[A-Za-z_]\w*\.[A-Za-z_]\w*)*)",
    re.IGNORECASE,
)
_SET_PLUS_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\+=\s*\{", re.IGNORECASE)


class LadybugUnavailable(RuntimeError):
    """Raised when the optional ``ladybug`` package is not installed."""


def require_ladybug() -> Any:
    """Import the optional ``ladybug`` package or raise a clear install hint."""
    try:
        import ladybug  # noqa: PLC0415 - optional dependency
    except ImportError as exc:
        raise LadybugUnavailable(
            "The LadybugDB graph backend needs the optional 'ladybug' extra. "
            f"Install it with:\n  {INSTALL_HINT}"
        ) from exc
    return ladybug


def default_output(repo_root: Path, slug: str) -> Path:
    """Default database path: ``<repo_root>/knowledge-graph/<slug>.lbug``."""
    if not slug or not _SLUG_RE.match(slug):
        raise ValueError(f"invalid slug for the LadybugDB file name: {slug!r}")
    return Path(repo_root).resolve() / "knowledge-graph" / f"{slug}.lbug"


# --------------------------------------------------------------------------- small query helpers


def _rows(conn: Any, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    res = conn.execute(query, params or {})
    cols = res.get_column_names()
    return [dict(zip(cols, row)) for row in res.get_all()]


def _scalar(conn: Any, query: str, params: dict[str, Any] | None = None) -> Any:
    return conn.execute(query, params or {}).get_next()[0]


def _clean(props: dict[str, Any] | None) -> dict[str, Any]:
    """Drop internal keys and NULL columns so a node/rel dict looks like Neo4j ``properties()``."""
    return {k: v for k, v in (props or {}).items() if k not in _INTERNAL_KEYS and v is not None}


def _check_ident(name: str, what: str) -> str:
    if not _IDENT_RE.match(name):
        raise BuildError(f"{what} {name!r} is not a valid LadybugDB identifier")
    return name


# --------------------------------------------------------------------------- seed adaptation


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split on ``sep`` outside quotes and brackets."""
    parts, depth, quote, buf = [], 0, "", []
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
            buf.append(ch)
        elif ch in "[({":
            depth += 1
            buf.append(ch)
        elif ch in "])}":
            depth -= 1
            buf.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _matching_brace(text: str, start: int) -> int:
    """Index of the ``}`` closing the ``{`` at ``start`` (quote-aware), or -1."""
    depth, quote, i = 0, "", start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def adapt_seed_statement(stmt: str) -> str:
    """Rewrite the Neo4j-only seed syntax LadybugDB rejects.

    * ``REMOVE x.prop[, y.prop]`` -> ``SET x.prop = NULL[, y.prop = NULL]``
    * ``SET x += {k: v, ...}``     -> ``SET x.k = v, ...`` (literal maps only)

    Label mutation (``SET n:Label`` / ``REMOVE n:Label``) has no LadybugDB equivalent and is left
    unchanged, so it fails with a clear error naming the seed file.
    """
    stmt = _REMOVE_RE.sub(
        lambda m: "SET " + ", ".join(f"{p.strip()} = NULL" for p in m.group(1).split(",")),
        stmt,
    )
    while True:
        m = _SET_PLUS_RE.search(stmt)
        if not m:
            return stmt
        brace = m.end() - 1
        end = _matching_brace(stmt, brace)
        if end < 0:
            return stmt
        var = m.group(1)
        assigns = []
        for item in _split_top_level(stmt[brace + 1 : end]):
            if not item.strip():
                continue
            key, sep, val = item.partition(":")
            if not sep:
                return stmt  # not a literal map; let LadybugDB report it
            assigns.append(f"{var}.{key.strip().strip('`')} = {val.strip()}")
        stmt = stmt[: m.start()] + ", ".join(assigns) + stmt[end + 1 :]


# --------------------------------------------------------------------------- schema layout


def _load_yaml_section(root: Path, name: str, key: str) -> dict[str, Any]:
    p = root / "scientific-governance" / "scientific-claim-rules" / name
    if not p.is_file():
        return {}
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get(key) or {}


def _claim_json_types(root: Path) -> dict[str, str]:
    p = root / "claims" / "schema.json"
    if not p.is_file():
        return {}
    try:
        props = json.loads(p.read_text(encoding="utf-8")).get("properties") or {}
    except ValueError:
        return {}
    out: dict[str, str] = {}
    for k, spec in props.items():
        t = spec.get("type") if isinstance(spec, dict) else None
        types = [t] if isinstance(t, str) else [x for x in (t or []) if x != "null"]
        if len(types) == 1 and types[0] in JSON_SCHEMA_TYPES:
            out[k] = JSON_SCHEMA_TYPES[types[0]]
    return out


def _value_type(v: Any) -> str | None:
    if isinstance(v, bool):
        return "BOOLEAN"
    if isinstance(v, int):
        return "INT64"
    if isinstance(v, float):
        return "DOUBLE"
    if isinstance(v, (list, tuple)):
        return "STRING[]"
    if isinstance(v, str):
        return "STRING"
    return None


def _edge_prop_type(spec: Any) -> str:
    t = spec.get("type") if isinstance(spec, dict) else None
    return {"string": "STRING", "integer": "INT64", "number": "DOUBLE", "boolean": "BOOLEAN", "array": "STRING[]"}.get(
        t, "STRING"
    )


def schema_layout(plan: dict[str, Any], inp: dict[str, Any]) -> dict[str, Any]:
    """Derive node tables, column types and relationship tables from the governance specs + plan."""
    root = Path(inp["root"])
    ns: dict[str, Any] = inp["node_schemas"]
    et: dict[str, Any] = inp["edge_types"]
    entity_labels = sorted(plan["entity_labels"])
    claim_types = _claim_json_types(root)

    node_cols: dict[str, list[str]] = {}
    node_pks: dict[str, str] = {}
    for label, spec in ns.items():
        _check_ident(label, "node label")
        cols = list(dict.fromkeys(list(spec.get("required") or []) + list(spec.get("optional") or [])))
        if label == "Claim":
            pk = "claim_id"
        elif "id" in cols:
            pk = "id"
        elif label == "Publication":
            pk = "pmid"
        else:
            pk = next((c for c in spec.get("unique_on") or [] if c in cols), cols[0] if cols else "id")
        if pk not in cols:
            cols.insert(0, pk)
        node_cols[label], node_pks[label] = cols, pk
    if "Claim" not in node_cols or "Publication" not in node_cols:
        raise BuildError("node_schemas.yaml must define Claim and Publication")
    node_cols["Counter"], node_pks["Counter"] = ["name", "value"], "name"

    # Columns the plan writes even when the schema does not list them.
    def need(label: str, col: str) -> None:
        if col not in node_cols[label]:
            node_cols[label].append(col)

    for c in plan["claims"]:
        for k in c["props"]:
            need("Claim", k)
    for p in plan["publications"].values():
        for k in p:
            need("Publication", k)
    for ident, label in plan["entities"].items():
        if plan["names"].get(ident):
            need(label, _name_key(label))

    observed: dict[tuple[str, str], str] = {}
    for c in plan["claims"]:
        for k, v in c["props"].items():
            if (t := _value_type(v)) and ("Claim", k) not in observed:
                observed[("Claim", k)] = t
    for p in plan["publications"].values():
        for k, v in p.items():
            if (t := _value_type(v)) and ("Publication", k) not in observed:
                observed[("Publication", k)] = t

    col_types: dict[str, dict[str, str]] = {}
    for label, cols in node_cols.items():
        types = {}
        for col in cols:
            _check_ident(col, f"{label} property")
            if label == "Counter":
                types[col] = "INT64" if col == "value" else "STRING"
            elif label == "Claim" and col in claim_types:
                types[col] = claim_types[col]
            elif (label, col) in observed:
                types[col] = observed[(label, col)]
            elif col == node_pks[label]:
                types[col] = "STRING"
            else:
                types[col] = DEFAULT_PROP_TYPES.get(col, "STRING")
        col_types[label] = types

    # Relationship columns: core + qualifier slots + edge_properties declared in edge_constraints.yaml.
    edge_cols = dict(CORE_EDGE_COLS)
    for spec in et.values():
        for k in (spec or {}).get("qualifier_slots") or {}:
            edge_cols.setdefault(k, "STRING")
    for k, spec in _load_yaml_section(root, "edge_constraints.yaml", "edge_properties").items():
        edge_cols.setdefault(str(k), DEFAULT_PROP_TYPES.get(str(k), _edge_prop_type(spec)))
    for k in edge_cols:
        _check_ident(k, "relationship property")

    rels: dict[str, dict[str, Any]] = {}
    for rtype, spec in et.items():
        _check_ident(rtype, "relationship type")
        spec = spec or {}
        pairs = [
            (f, t)
            for f in spec.get("from") or []
            for t in spec.get("to") or []
            if f in node_cols and t in node_cols
        ]
        rels[rtype] = {"pairs": pairs, "bio": bool(spec.get("biolink_predicate")) and rtype not in LINK_TYPES}
    # make_plan() allows HAS_SUBJECT/HAS_OBJECT to any entity label and always writes EXTRACTED_FROM.
    for lt in LINK_TYPES:
        r = rels.setdefault(lt, {"pairs": [], "bio": False})
        r["pairs"] += [("Claim", lbl) for lbl in entity_labels if ("Claim", lbl) not in r["pairs"]]
    ef = rels.setdefault("EXTRACTED_FROM", {"pairs": [], "bio": False})
    if ("Claim", "Publication") not in ef["pairs"]:
        ef["pairs"].append(("Claim", "Publication"))
    for e in plan["edges"]:
        pair = (e["slabel"], e["olabel"])
        if pair not in rels[e["predicate"]]["pairs"]:
            rels[e["predicate"]]["pairs"].append(pair)
    rels = {k: v for k, v in rels.items() if v["pairs"]}
    for rtype, r in rels.items():
        r["cols"] = {} if rtype in PROPLESS_RELS else edge_cols
        r["group"] = len(r["pairs"]) > 1

    return {
        "node_cols": node_cols,
        "node_pks": node_pks,
        "col_types": col_types,
        "entity_labels": entity_labels,
        "rels": rels,
    }


def create_schema(conn: Any, layout: dict[str, Any]) -> None:
    for label, cols in layout["node_cols"].items():
        pk, types = layout["node_pks"][label], layout["col_types"][label]
        defs = ", ".join(f"{c} {types[c]}" + (" PRIMARY KEY" if c == pk else "") for c in cols)
        conn.execute(f"CREATE NODE TABLE {label}({defs})")
    for rtype, r in layout["rels"].items():
        parts = [f"FROM {f} TO {t}" for f, t in r["pairs"]] + [f"{k} {t}" for k, t in r["cols"].items()]
        kind = "REL TABLE GROUP" if r["group"] else "REL TABLE"
        conn.execute(f"CREATE {kind} {rtype}({', '.join(parts)})")


# --------------------------------------------------------------------------- bulk loading


def _csv_list_safe(v: list[Any]) -> bool:
    return all(
        isinstance(x, str) and x and x == x.strip() and not set(x) & set(",[]{}\"'\\\n\r") for x in v
    )


def _csv_cell(v: Any) -> str:
    """Encode one CSV cell: NULL is an unquoted empty cell, strings are always quoted."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        v = "[" + ",".join(str(x) for x in v) + "]"
    return '"' + str(v).replace('"', '""') + '"'


def _copy_rows(
    conn: Any,
    csv_dir: Path,
    table: str,
    cols: list[str],
    rows: list[dict[str, Any]],
    *,
    pk: str,
    list_cols: set[str],
    tag: str = "",
    rel_opts: str = "",
) -> None:
    """COPY rows into ``table``; list values CSV cannot encode exactly are set afterwards by parameter."""
    if not rows:
        return
    deferred: list[tuple[Any, str, Any]] = []
    p = csv_dir / f"{table}{tag}.csv"
    with p.open("w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(cols) + "\n")
        for row in rows:
            cells = []
            for c in cols:
                v = row.get(c)
                if c in list_cols and isinstance(v, (list, tuple)) and not _csv_list_safe(list(v)):
                    deferred.append((row[pk], c, list(v)))
                    v = None
                cells.append(_csv_cell(v))
            fh.write(",".join(cells) + "\n")
    opts = (
        (rel_opts + ", " if rel_opts else "")
        + "HEADER=true, PARALLEL=false, DELIM=',', QUOTE='\"', ESCAPE='\"', AUTO_DETECT=false"
    )
    conn.execute(f"COPY {table} FROM '{p.as_posix()}' ({opts})")
    for key, col, val in deferred:
        conn.execute(f"MATCH (n:{table} {{{pk}: $k}}) SET n.{col} = $v", {"k": key, "v": val})


def apply_plan(conn: Any, plan: dict[str, Any], layout: dict[str, Any], csv_dir: Path) -> dict[str, Any]:
    """Populate an empty database from seeds + plan (same order and semantics as the Neo4j builder)."""
    rep: dict[str, Any] = {"names": {"seed": 0, "table": 0, "id only": []}}
    node_cols, col_types, rels = layout["node_cols"], layout["col_types"], layout["rels"]
    csv_dir.mkdir(parents=True, exist_ok=True)

    # 1. Seeds
    for f in plan["seed_files"]:
        for stmt in split_statements(f):
            try:
                conn.execute(adapt_seed_statement(stmt))
            except Exception as exc:  # noqa: BLE001 - surface the seed file and statement
                raise BuildError(
                    f"{Path(f).name}: seed statement failed in LadybugDB: {exc}\n  {stmt[:300]}"
                ) from exc

    # 2. Default result_polarity on every relationship except the claim link types
    for rtype, r in rels.items():
        if "result_polarity" in r["cols"]:
            conn.execute(f"MATCH ()-[r:{rtype}]->() WHERE r.result_polarity IS NULL SET r.result_polarity = 'positive'")

    # 3. Counter nodes raised to the claim-folder floor
    for name, floor in plan["counters"].items():
        conn.execute("MERGE (c:Counter {name: $n}) ON CREATE SET c.value = 0", {"n": name})
        conn.execute(
            "MATCH (c:Counter {name: $n}) SET c.value = CASE WHEN c.value >= $v THEN c.value ELSE $v END",
            {"n": name, "v": floor},
        )

    # 4. Entities: reuse seed nodes, bulk-load the rest
    has_name = any("name" in c for c in node_cols.values())
    has_symbol = any("symbol" in c for c in node_cols.values())
    name_expr = (
        "coalesce(n.name, n.symbol)" if has_name and has_symbol else "n.name" if has_name else "n.symbol" if has_symbol else "NULL"
    )
    existing = {
        r["id"]: (r["label"], r["name"])
        for r in _rows(conn, f"MATCH (n) WHERE n.id IS NOT NULL RETURN n.id AS id, label(n) AS label, {name_expr} AS name")
    }
    new_by_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ident, label in plan["entities"].items():
        nm = plan["names"].get(ident)
        nk = _name_key(label)
        if ident in existing:
            if existing[ident][0] != label:
                raise BuildError(f"{ident}: claims say {label}, seeds hold {existing[ident][0]}")
            if existing[ident][1]:
                rep["names"]["seed"] += 1
                continue
            if nm:
                conn.execute(f"MATCH (n:{label} {{id: $id}}) SET n.{nk} = $nm", {"id": ident, "nm": nm})
        else:
            new_by_label[label].append({"id": ident, nk: nm})
        if nm:
            rep["names"]["table"] += 1
        else:
            rep["names"]["id only"].append((ident, label))
    for label, rows in sorted(new_by_label.items()):
        lists = {c for c, t in col_types[label].items() if t.endswith("[]")}
        _copy_rows(conn, csv_dir, label, node_cols[label], rows, pk="id", list_cols=lists)

    # 5. Publications (MERGE semantics: seeds may already hold some)
    pub_pk = layout["node_pks"]["Publication"]
    seeded_pubs = {r["k"] for r in _rows(conn, f"MATCH (p:Publication) RETURN p.{pub_pk} AS k")}
    new_pubs = []
    for p in plan["publications"].values():
        if p["pmid"] in seeded_pubs:
            for k, v in p.items():
                if k != "pmid":
                    conn.execute(f"MATCH (p:Publication {{pmid: $id}}) SET p.{k} = $v", {"id": p["pmid"], "v": v})
        else:
            new_pubs.append(p)
    pub_lists = {c for c, t in col_types["Publication"].items() if t.endswith("[]")}
    _copy_rows(conn, csv_dir, "Publication", node_cols["Publication"], new_pubs, pk=pub_pk, list_cols=pub_lists)

    # 6. Claims, EXTRACTED_FROM, HAS_SUBJECT / HAS_OBJECT
    claim_lists = {c for c, t in col_types["Claim"].items() if t.endswith("[]")}
    _copy_rows(
        conn, csv_dir, "Claim", node_cols["Claim"], [c["props"] for c in plan["claims"]], pk="claim_id", list_cols=claim_lists
    )

    def copy_rel(rtype: str, to_label: str, pairs: list[tuple[str, str]], tag: str) -> None:
        if not pairs:
            return
        p = csv_dir / f"rel_{rtype}{tag}.csv"
        with p.open("w", encoding="utf-8", newline="") as fh:
            fh.write("from,to\n")
            for a, b in pairs:
                fh.write(f"{_csv_cell(a)},{_csv_cell(b)}\n")
        opts = f"from='Claim', to='{to_label}', " if rels[rtype]["group"] else ""
        conn.execute(
            f"COPY {rtype} FROM '{p.as_posix()}' "
            f"({opts}HEADER=true, PARALLEL=false, DELIM=',', QUOTE='\"', ESCAPE='\"', AUTO_DETECT=false)"
        )

    copy_rel("EXTRACTED_FROM", "Publication", [(c["claim_id"], c["pmid"]) for c in plan["claims"]], "")
    grouped: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for c in plan["claims"]:
        for lt, ident in c["links"]:
            grouped[(lt, plan["entities"][ident])].append((c["claim_id"], ident))
    for (lt, lbl), pairs in sorted(grouped.items()):
        copy_rel(lt, lbl, pairs, f"_{lbl}")

    # 7. Summary edges, coalesced on (subject, predicate, object, polarity)
    for e in plan["edges"]:
        conn.execute(
            f"MATCH (a:{e['slabel']} {{id: $s}}), (b:{e['olabel']} {{id: $o}}) "
            f"MERGE (a)-[r:{e['predicate']} {{result_polarity: $pol}}]->(b) "
            "SET r.claim_ids = $ids, r.first_reported = $first",
            {"s": e["subject"], "o": e["object"], "pol": e["polarity"], "ids": e["claim_ids"], "first": e["first_reported"]},
        )

    # 8. Biolink predicate + qualifier slots on every biological relationship (seed ones included)
    for pred, spec in plan["edge_types"].items():
        if spec and spec.get("biolink_predicate") and pred not in LINK_TYPES and pred in rels:
            props = {"biolink_predicate": spec["biolink_predicate"], **(spec.get("qualifier_slots") or {})}
            sets = ", ".join(f"r.{k} = $p_{k}" for k in props)
            conn.execute(f"MATCH ()-[r:{pred}]->() SET {sets}", {f"p_{k}": v for k, v in props.items()})

    # 9. Accepted Assertions (Assertion nodes + CITES_CLAIM + SUPERSEDES edges)
    assertion_plan = plan.get("assertion_plan")
    if assertion_plan is not None:
        from khepri.core.assertion_graph import apply_assertion_plan_ladybug

        rep["assertions"] = apply_assertion_plan_ladybug(conn, assertion_plan)
    return rep


def build_fts_index(conn: Any) -> None:
    """BM25 full-text index ``claim_text_idx`` over ``Claim.claim_text``."""
    try:
        try:
            conn.execute("LOAD fts")
        except Exception:  # noqa: BLE001 - not installed yet
            conn.execute("INSTALL fts")
            conn.execute("LOAD fts")
    except Exception as exc:  # noqa: BLE001
        raise BuildError(f"could not load the LadybugDB fts extension (first install needs network): {exc}") from exc
    conn.execute("CALL CREATE_FTS_INDEX('Claim', 'claim_text_idx', ['claim_text'])")


# --------------------------------------------------------------------------- verification


def _node_tables(conn: Any) -> list[str]:
    return [t["name"] for t in _rows(conn, "CALL show_tables() RETURN name, type") if t["type"] == "NODE"]


def _rel_tables(conn: Any) -> set[str]:
    return {t["name"] for t in _rows(conn, "CALL show_tables() RETURN name, type") if t["type"] == "REL"}


def _columns(conn: Any, table: str) -> list[str]:
    return [r["name"] for r in _rows(conn, f"CALL table_info('{table}') RETURN name")]


def verify_graph(conn: Any, plan: dict[str, Any]) -> list[tuple[str, bool, str]]:
    """The checks of the Neo4j builder's ``verify_graph()``, same names and order."""
    res: list[tuple[str, bool, str]] = []
    add = lambda n, ok, d="": res.append((n, bool(ok), d))  # noqa: E731
    tables = set(_node_tables(conn))
    rel_tables = _rel_tables(conn)
    n_claims = len(plan["claims"])
    has_claim = "Claim" in tables

    add(
        "Claim nodes equal accepted files",
        (_scalar(conn, "MATCH (c:Claim) RETURN count(c)") if has_claim else 0) == n_claims,
        f"{n_claims}",
    )
    got = {}
    if has_claim:
        got = {(p := _clean(r["c"])).get("claim_id"): p for r in _rows(conn, "MATCH (c:Claim) RETURN c")}
    bad = sum(got.get(c["claim_id"]) != c["props"] for c in plan["claims"])
    add("every Claim node holds exact schema properties", bad == 0, f"{bad} differ")

    n_links = sum(len(c["links"]) for c in plan["claims"])
    link_tables = [lt for lt in LINK_TYPES if lt in rel_tables]
    n_got = (
        _scalar(conn, f"MATCH (:Claim)-[r:{'|'.join(link_tables)}]->() RETURN count(r)") if link_tables and has_claim else 0
    )
    add("HAS_SUBJECT + HAS_OBJECT links match related_nodes", n_got == n_links, f"{n_links}")
    n_ef = (
        _scalar(conn, "MATCH (:Claim)-[r:EXTRACTED_FROM]->(:Publication) RETURN count(r)")
        if "EXTRACTED_FROM" in rel_tables
        else 0
    )
    add("one EXTRACTED_FROM per claim", n_ef == n_claims)
    n_pub = _scalar(conn, "MATCH (p:Publication) RETURN count(p)") if "Publication" in tables else 0
    add("Publication nodes equal source papers", n_pub == len(plan["publications"]), f"{len(plan['publications'])}")
    add("no ABOUT edge", "ABOUT" not in rel_tables or _scalar(conn, "MATCH ()-[r:ABOUT]->() RETURN count(r)") == 0)

    stale = set(STALE_NODE_PROPS) | {"subject", "subject_id", "object", "object_id", "predicate"}
    n_stale = 0
    for t in sorted(tables):
        for col in _columns(conn, t):
            if col in stale:
                n_stale += _scalar(conn, f"MATCH (n:{t}) WHERE n.{col} IS NOT NULL RETURN count(n)")
    add("no stale property on any node", n_stale == 0)

    claims_by_edge: dict[tuple[Any, ...], tuple[Any, Any]] = {}
    for t in sorted(rel_tables):
        if "claim_ids" in _columns(conn, t):
            for r in _rows(
                conn,
                f"MATCH (a)-[e:{t}]->(b) WHERE e.claim_ids IS NOT NULL RETURN a.id AS s, e.result_polarity AS p, "
                "b.id AS o, e.claim_ids AS ids, e.first_reported AS fr",
            ):
                claims_by_edge[(r["s"], t, r["o"], r["p"])] = (r["ids"], r["fr"])
    want = {
        (e["subject"], e["predicate"], e["object"], e["polarity"]): (e["claim_ids"], e["first_reported"])
        for e in plan["edges"]
    }
    add("summary edges match claims", claims_by_edge == want, f"{len(want)} edges")

    id_counts: dict[Any, int] = defaultdict(int)
    for t in sorted(tables):
        if "id" in _columns(conn, t):
            for r in _rows(conn, f"MATCH (n:{t}) WHERE n.id IS NOT NULL RETURN n.id AS i"):
                id_counts[r["i"]] += 1
    add("no duplicate entity id", not any(k > 1 for k in id_counts.values()))

    ctr = (
        {r["n"]: r["v"] for r in _rows(conn, "MATCH (c:Counter) RETURN c.name AS n, c.value AS v")}
        if "Counter" in tables
        else {}
    )
    add(
        "counters at or above folder floor",
        all(ctr.get(k, -1) >= v for k, v in plan["counters"].items()),
        str(ctr),
    )
    assertion_plan = plan.get("assertion_plan")
    if assertion_plan and assertion_plan.get("nodes"):
        n_a = _scalar(conn, "MATCH (a:Assertion) RETURN count(a)") if "Assertion" in tables else 0
        add("Assertion nodes equal accepted files", n_a == len(assertion_plan["nodes"]), f"{n_a}")
        n_cc = _scalar(conn, "MATCH (:Assertion)-[r:CITES_CLAIM]->(:Claim) RETURN count(r)") if "CITES_CLAIM" in rel_tables else 0
        add("CITES_CLAIM edges match assertion arguments", n_cc == len(assertion_plan["cites_edges"]), f"{n_cc}")
    return res


def canonical_graph(conn: Any) -> dict[str, list[str]]:
    """Whole graph as sorted JSON strings, same shape as the Neo4j ``canonical_graph()``.

    Only user tables listed by ``show_tables()`` are read, so FTS index internals never enter it.
    """
    j = lambda x: json.dumps(x, sort_keys=True, default=str)  # noqa: E731
    nodes = [
        j([[t], _clean(r["n"])]) for t in sorted(_node_tables(conn)) for r in _rows(conn, f"MATCH (n:{t}) RETURN n")
    ]
    rels = [
        j([[r["al"]], _clean(r["a"]), t, _clean(r["e"]), [r["bl"]], _clean(r["b"])])
        for t in sorted(_rel_tables(conn))
        for r in _rows(conn, f"MATCH (a)-[e:{t}]->(b) RETURN label(a) AS al, a, e, label(b) AS bl, b")
    ]
    return {"nodes": sorted(nodes), "rels": sorted(rels)}


def graph_counts(conn: Any) -> dict[str, Any]:
    by_label = {t: n for t in sorted(_node_tables(conn)) if (n := _scalar(conn, f"MATCH (n:{t}) RETURN count(n)"))}
    by_rel = {t: n for t in sorted(_rel_tables(conn)) if (n := _scalar(conn, f"MATCH ()-[r:{t}]->() RETURN count(r)"))}
    return {
        "nodes by label": by_label,
        "relationships by type": by_rel,
        "total": {"nodes": sum(by_label.values()), "edges": sum(by_rel.values())},
    }


# --------------------------------------------------------------------------- build / check


def _prepare(repo_root: Path, validate: bool) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from khepri.core.assertion_graph import load_accepted_assertions, make_assertion_plan

    inp = load_inputs(repo_root, validate=validate)
    plan = make_plan(inp)
    plan["assertion_plan"] = make_assertion_plan(load_accepted_assertions(repo_root))
    return inp, plan, schema_layout(plan, inp)


def _build_file(lb: Any, db_path: Path, plan: dict[str, Any], layout: dict[str, Any], *, fts: bool) -> dict[str, Any]:
    """Build a database at ``db_path`` and verify it; the file is checkpointed and closed on return."""
    t0 = time.perf_counter()
    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    try:
        create_schema(conn, layout)
        rep = apply_plan(conn, plan, layout, db_path.parent / "csv")
        t_load = time.perf_counter()
        if fts:
            build_fts_index(conn)
        t_fts = time.perf_counter()
        checks = verify_graph(conn, plan)
        cnt = graph_counts(conn)
        t_verify = time.perf_counter()
        conn.execute("CHECKPOINT")
    finally:
        conn.close()
        db.close()
    return {
        "rep": rep,
        "checks": checks,
        "counts": cnt,
        "ok": all(c[1] for c in checks),
        "timings": {"build_s": t_load - t0, "fts_s": t_fts - t_load, "verify_s": t_verify - t_fts},
    }


def build_database(
    repo_root: Path,
    output: Path,
    *,
    apply: bool = False,
    fts: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """Build in a temp dir, verify, and (with ``apply``) atomically replace ``output`` if all checks pass."""
    lb = require_ladybug()
    output = Path(output).resolve()
    t0 = time.perf_counter()
    _, plan, layout = _prepare(repo_root, validate)
    t_plan = time.perf_counter()
    if apply:
        output.parent.mkdir(parents=True, exist_ok=True)
    tmp_parent = output.parent if apply else None  # same filesystem so os.replace is atomic
    written = False
    with tempfile.TemporaryDirectory(dir=tmp_parent, prefix=".khepri_lbug_build_") as tmpdir:
        tmp_db = Path(tmpdir) / "graph.lbug"
        res = _build_file(lb, tmp_db, plan, layout, fts=fts)
        size = tmp_db.stat().st_size
        if apply and res["ok"]:
            wal = output.with_name(output.name + ".wal")
            if wal.exists():
                wal.unlink()
            os.replace(tmp_db, output)
            written = True
    res.update(
        plan=plan,
        output=output,
        written=written,
        apply=apply,
        size_bytes=size,
    )
    res["timings"].update(plan_s=t_plan - t0, total_s=time.perf_counter() - t0)
    return res


def check_database(repo_root: Path, target: Path, *, validate: bool = True) -> dict[str, Any]:
    """Verify an existing ``.lbug`` file and compare it to a fresh build; never writes ``target``."""
    lb = require_ladybug()
    target = Path(target).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"LadybugDB file does not exist: {target}")
    t0 = time.perf_counter()
    _, plan, layout = _prepare(repo_root, validate)
    db = lb.Database(str(target), read_only=True)
    conn = lb.Connection(db)
    try:
        checks = verify_graph(conn, plan)
        before = canonical_graph(conn)
        cnt = graph_counts(conn)
    finally:
        conn.close()
        db.close()
    with tempfile.TemporaryDirectory(prefix=".khepri_lbug_check_") as tmpdir:
        tmp_db = Path(tmpdir) / "fresh.lbug"
        _build_file(lb, tmp_db, plan, layout, fts=False)
        fdb = lb.Database(str(tmp_db), read_only=True)
        fconn = lb.Connection(fdb)
        try:
            after = canonical_graph(fconn)
        finally:
            fconn.close()
            fdb.close()
    same = before == after
    diff = {
        k: {"only_in_existing": len(set(before[k]) - set(after[k])), "only_in_fresh": len(set(after[k]) - set(before[k]))}
        for k in ("nodes", "rels")
    }
    return {
        "ok": same and all(c[1] for c in checks),
        "same": same,
        "checks": checks,
        "counts": cnt,
        "diff": {} if same else diff,
        "plan": plan,
        "elapsed_s": time.perf_counter() - t0,
    }


def _print_checks(checks: list[tuple[str, bool, str]]) -> None:
    for name, ok, detail in checks:
        print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail and not ok else ""))


def run_build_ladybug(
    repo_root: Path,
    *,
    slug: str,
    output: Path | None = None,
    apply: bool = False,
    check: bool = False,
    fts: bool = False,
    validate: bool = True,
) -> int:
    """Build, dry-run or check the LadybugDB graph; prints a report and returns an exit code.

    * default (dry run): build in a temp dir, run every check, discard; 0 iff all checks pass.
    * ``apply=True``: same, then atomically replace ``output`` only when every check passes.
    * ``check=True``: compare the existing ``output`` with a fresh build; never writes (wins over apply).
    """
    repo_root = Path(repo_root).resolve()
    target = Path(output).resolve() if output else default_output(repo_root, slug)
    try:
        require_ladybug()
        if check:
            res = check_database(repo_root, target, validate=validate)
            print(f"checked {target} against {len(res['plan']['claims'])} accepted claims -> {res['counts']['total']}")
            _print_checks(res["checks"])
            print(f"existing .lbug equals fresh build: {res['same']}")
            for k, d in res["diff"].items():
                print(f"  {k}: {d['only_in_existing']} only in existing, {d['only_in_fresh']} only in fresh build")
            return 0 if res["ok"] else 1

        res = build_database(repo_root, target, apply=apply, fts=fts, validate=validate)
        plan, rep, tm = res["plan"], res["rep"], res["timings"]
        print(f"built from {len(plan['claims'])} accepted claims, {len(plan['seed_files'])} seeds -> {res['counts']['total']}")
        print(
            f"entity names: seed={rep['names']['seed']} table={rep['names']['table']} "
            f"id_only={len(rep['names']['id only'])}"
        )
        print(f"nodes by label: {res['counts']['nodes by label']}")
        print(f"relationships by type: {res['counts']['relationships by type']}")
        print(
            f"timings: plan={tm['plan_s']:.2f}s build={tm['build_s']:.2f}s fts={tm['fts_s']:.2f}s "
            f"verify={tm['verify_s']:.2f}s total={tm['total_s']:.2f}s | size={res['size_bytes'] / 1048576:.2f} MB"
        )
        _print_checks(res["checks"])
        if res["written"]:
            print(f"WROTE {target}")
        elif not res["ok"]:
            print(f"NOT WRITTEN (check failed): {target} left untouched")
        else:
            print(f"DRY RUN: {target} not written (pass --apply to write)")
        return 0 if res["ok"] else 1
    except (BuildError, LadybugUnavailable, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
