"""Knowledge graph overview figures: composition bars, 2D hairball, and a rotating 3D hairball GIF.

Figures (paths relative to the repository root):
  * docs/graph_hairball.png     — biological entity network (typed Biolink claim edges + seed edges)
  * docs/graph_composition.png  — node counts by ontology label and typed edges by predicate
  * docs/graph_hairball_3d.gif  — Pages-only 360° rotation of the hairball (never committed)

Graph data comes from `khepri.core.stats.compute_graph_stats`, i.e. the deterministic
`graph_builder.load_inputs(validate=False)` + `make_plan()` merged with the 0*.cypher seeds. No graph
database is needed, and the figures match both the Neo4j and the LadybugDB builds.

Plotting dependencies (matplotlib, numpy, networkx, scipy) are optional: install with
`uv sync --extra docs`.
"""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

HAIRBALL_PNG = Path("docs") / "graph_hairball.png"
COMPOSITION_PNG = Path("docs") / "graph_composition.png"
HAIRBALL_GIF = Path("docs") / "graph_hairball_3d.gif"

# Calm, muted scientific palette (desaturated editorial tones)
LABEL_COLORS: dict[str, str] = {
    "Gene": "#5B7C99",
    "Protein": "#8B7AA8",
    "Disease": "#C46D6D",
    "Phenotype": "#D49A6A",
    "Drug": "#6B9B8A",
    "Pathway": "#6E9BAA",
    "Mutation": "#B57C94",
    "Variant": "#B57C94",
    "CellLine": "#8FA373",
    "AnimalModel": "#BFA26B",
    "ClinicalTrial": "#7B86A8",
    "Dataset": "#6A8E8A",
    "Claim": "#64748B",
    "Publication": "#94A3B8",
}
DEFAULT_COLOR = "#8C98A9"
EDGE_BAR_COLOR = "#64829E"

# Group predicates into 3 edge line styles for the biological network
THERAPEUTIC_PREDICATES = frozenset({"TREATS", "BENEFICIAL_IN_MODELS_OF", "HAS_ADVERSE_EVENT"})
MOLECULAR_PREDICATES = frozenset(
    {"INHIBITS", "ACTIVATES", "ENCODES", "PART_OF", "HOMOLOGOUS_TO", "FOUND_IN", "TARGETS"}
)
EDGE_STYLE_SPEC: dict[str, dict[str, str]] = {
    "clinical": {"ls": "-", "color": "#8E9BAE", "label": "Disease / Phenotype"},
    "molecular": {"ls": "--", "color": "#7D7396", "label": "Molecular / Pathway"},
    "therapeutic": {"ls": ":", "color": "#558574", "label": "Therapeutic / Safety"},
}
# Example-triple predicate preference when no explicit triples are configured
EXAMPLE_PREDICATE_ORDER = ("TREATS", "INHIBITS", "HAS_PHENOTYPE", "ENCODES", "ACTIVATES")
MAX_EXAMPLE_PREDICATE_LEN = 16

_INSTALL_HINT = "graph figures need the docs extra: run `uv sync --extra docs` (matplotlib, numpy, networkx, scipy)"


def _deps() -> SimpleNamespace:
    """Lazily import plotting dependencies with a clear install hint."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import networkx as nx
        import numpy as np
        from matplotlib.animation import FuncAnimation, PillowWriter
        from matplotlib.lines import Line2D
        from matplotlib.patches import FancyArrowPatch
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise ImportError(_INSTALL_HINT) from exc
    return SimpleNamespace(
        plt=plt, nx=nx, np=np, FuncAnimation=FuncAnimation, PillowWriter=PillowWriter,
        Line2D=Line2D, FancyArrowPatch=FancyArrowPatch,
    )


def _short_name(ident: str, names: dict[str, str], max_len: int = 24) -> str:
    raw = names.get(ident) or ident
    if len(raw) <= max_len:
        return raw
    return raw[: max_len - 1].rstrip() + "…"


def _is_curie_fallback(ident: str, names: dict[str, str]) -> bool:
    return ident not in names or not names[ident]


def build_bio_network(gstats: dict[str, Any]) -> Any:
    """Undirected biological entity network aggregated across typed biological edges."""
    nx = _deps().nx
    G = nx.Graph()
    entities = gstats["entities"]
    names = gstats["names"]
    edge_acc: dict[tuple[str, str], dict[str, Any]] = {}
    node_claims: dict[str, int] = defaultdict(int)

    for e in gstats["bio_edges"]:
        s, o = e["subject"], e["object"]
        if s == o:
            continue
        n_claims = max(1, len(e.get("claim_ids") or []))
        node_claims[s] += n_claims
        node_claims[o] += n_claims
        pair = (s, o) if s < o else (o, s)
        acc = edge_acc.setdefault(pair, {"claims": 0, "has_neg": False, "has_pos": False, "preds": set()})
        acc["claims"] += n_claims
        acc["preds"].add(e["predicate"])
        if e.get("polarity") == "negative":
            acc["has_neg"] = True
        else:
            acc["has_pos"] = True

    for (u, v), acc in sorted(edge_acc.items()):
        for nid in (u, v):
            if nid not in G:
                G.add_node(
                    nid,
                    label=entities.get(nid, "Entity"),
                    display_name=_short_name(nid, names),
                    is_named=not _is_curie_fallback(nid, names),
                    claim_support=node_claims[nid],
                )
        preds = acc["preds"]
        if preds & THERAPEUTIC_PREDICATES:
            edge_group = "therapeutic"
        elif preds & MOLECULAR_PREDICATES:
            edge_group = "molecular"
        else:
            edge_group = "clinical"
        G.add_edge(
            u,
            v,
            weight=1.0 + 0.35 * math.log1p(acc["claims"]),
            claims=acc["claims"],
            neg_only=acc["has_neg"] and not acc["has_pos"],
            edge_group=edge_group,
        )
    return G


def focus_entity_ids(cfg: Any, gstats: dict[str, Any]) -> set[str]:
    """Entities central to the disease: its MONDO ID plus entities named like a core gene or the disease."""
    if cfg is None:
        return set()
    out: set[str] = set()
    if getattr(cfg.disease, "mondo_id", ""):
        out.add(cfg.disease.mondo_id)
    wanted = {g.strip().lower() for g in getattr(cfg.disease, "core_genes", []) if g.strip()}
    wanted |= {cfg.disease.short_name.strip().lower(), cfg.disease.name.strip().lower()}
    wanted.discard("")
    for ident, name in gstats.get("names", {}).items():
        if name and name.strip().lower() in wanted:
            out.add(ident)
    return out


def select_example_triples(
    gstats: dict[str, Any],
    G: Any,
    max_examples: int = 2,
    *,
    preferred: list[tuple[str, str, str]] | None = None,
    focus_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Pick up to `max_examples` positive triples present in the network, one per predicate.

    Order: explicitly `preferred` (subject, predicate, object) keys first, then triples with named ends,
    short predicates (long ones overflow the arrow pill), a `focus_ids` entity, a predicate in
    EXAMPLE_PREDICATE_ORDER, and most claim support.
    """
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for e in gstats["bio_edges"]:
        if e.get("polarity", "positive") != "positive":
            continue
        if e["subject"] in G and e["object"] in G and e["subject"] != e["object"]:
            by_key[(e["subject"], e["predicate"], e["object"])] = e

    pref_rank = {tuple(k): i for i, k in enumerate(preferred or [])}
    focus = focus_ids or set()

    def rank(item: tuple[tuple[str, str, str], dict[str, Any]]) -> tuple:
        (s, p, o), e = item
        named = G.nodes[s]["is_named"] and G.nodes[o]["is_named"]
        pred_rank = EXAMPLE_PREDICATE_ORDER.index(p) if p in EXAMPLE_PREDICATE_ORDER else len(EXAMPLE_PREDICATE_ORDER)
        return (
            pref_rank.get((s, p, o), len(pref_rank)),
            0 if named else 1,
            0 if len(p) <= MAX_EXAMPLE_PREDICATE_LEN else 1,  # long predicates overflow the arrow pill
            0 if (s in focus or o in focus) else 1,
            pred_rank,
            -len(e.get("claim_ids") or []),
            s, p, o,
        )

    chosen: list[dict[str, Any]] = []
    used_preds: set[str] = set()
    for (_s, p, _o), e in sorted(by_key.items(), key=rank):
        if p in used_preds:
            continue
        chosen.append(e)
        used_preds.add(p)
        if len(chosen) >= max_examples:
            break
    return chosen


def _communities_init(H_main: Any, seed: int, dim: int, d: SimpleNamespace) -> tuple[dict, dict]:
    """Louvain communities, separated community centroids, and initial node positions."""
    nx, np = d.nx, d.np
    raw_comms = nx.community.louvain_communities(H_main, weight="weight", resolution=1.1, seed=seed)
    comms = sorted([sorted(c) for c in raw_comms], key=lambda c: (-len(c), c[0]))
    node_to_comm = {n: idx for idx, members in enumerate(comms) for n in members}

    super_G = nx.Graph()
    for idx, members in enumerate(comms):
        super_G.add_node(idx, size=len(members))
    for u, v in H_main.edges():
        cu, cv = node_to_comm[u], node_to_comm[v]
        if cu != cv:
            if super_G.has_edge(cu, cv):
                super_G[cu][cv]["w"] += 1.0
            else:
                super_G.add_edge(cu, cv, w=1.0)

    k_super = (1.45 if dim == 2 else 1.5) / math.sqrt(max(len(comms), 1))
    super_pos = nx.spring_layout(super_G, dim=dim, weight="w", k=k_super, iterations=160, seed=seed)
    c_coords = np.array([super_pos[i] for i in range(len(comms))], dtype=float)
    c_coords -= c_coords.mean(axis=0)
    c_coords = c_coords / max(float(np.abs(c_coords).max()), 1e-6) * 1.15

    # Minimum centroid separation proportional to cluster sizes so clusters never collapse
    r0, r1, gap = (0.14, 0.032, 0.12) if dim == 2 else (0.16, 0.035, 0.14)
    radii = [r0 + r1 * math.sqrt(len(m)) for m in comms]
    unit = np.zeros(dim)
    unit[0] = 1.0
    for _ in range(80):
        for i in range(len(comms)):
            for j in range(i + 1, len(comms)):
                diff = c_coords[i] - c_coords[j]
                dist = float(np.linalg.norm(diff))
                min_d = radii[i] + radii[j] + gap
                if dist < min_d:
                    direction = diff / max(dist, 1e-6) if dist > 1e-6 else unit
                    push = 0.52 * (min_d - dist) * direction
                    c_coords[i] += push
                    c_coords[j] -= push

    rng = np.random.default_rng(seed)
    init_pos: dict[str, Any] = {}
    for ci, members in enumerate(comms):
        center = c_coords[ci]
        members_by_deg = sorted(members, key=lambda n: (-H_main.degree(n), n))
        for rank, n in enumerate(members_by_deg):
            if rank == 0:
                init_pos[n] = np.array(center, dtype=float)
            elif dim == 2:
                angle = 2.0 * math.pi * (rank / max(len(members_by_deg) - 1, 1)) + float(rng.uniform(-0.15, 0.15))
                r_init = 0.06 + 0.14 * math.sqrt(rank / max(len(members_by_deg), 1))
                init_pos[n] = np.array(
                    [center[0] + r_init * math.cos(angle), center[1] + r_init * math.sin(angle)], dtype=float
                )
            else:
                vec = rng.normal(size=3)
                vec /= max(float(np.linalg.norm(vec)), 1e-6)
                r_init = 0.08 + 0.16 * math.sqrt(rank / max(len(members), 1))
                init_pos[n] = center + r_init * vec
    return node_to_comm, init_pos


def _layout_graph(H_main: Any, node_to_comm: dict, dim: int, d: SimpleNamespace) -> Any:
    """Strong intra-community attraction, weak cross-community / mega-hub pull."""
    H_layout = d.nx.Graph()
    H_layout.add_nodes_from(H_main.nodes())
    a_in, damp_in, a_out = (1.65, 0.16, 0.09) if dim == 2 else (1.75, 0.15, 0.10)
    for u, v, data in H_main.edges(data=True):
        max_d = max(H_main.degree(u), H_main.degree(v))
        claim_factor = 1.0 + 0.30 * math.log1p(data.get("claims", 1))
        if node_to_comm[u] == node_to_comm[v]:
            lw = a_in * claim_factor / (1.0 + damp_in * math.sqrt(max_d))
        else:
            lw = a_out * claim_factor / (1.0 + 0.25 * math.sqrt(max_d))
        H_layout.add_edge(u, v, layout_w=lw)
    return H_layout


def _compress_and_normalize(coords: Any, np: Any) -> Any:
    """Softly compress 97th-percentile tails so single leaf tendrils don't blow out whitespace."""
    coords = coords - coords.mean(axis=0)
    r = np.linalg.norm(coords, axis=1)
    p97 = max(float(np.percentile(r, 97)), 1e-6)
    scale_arr = np.where(r > p97, (p97 + 0.35 * (r - p97)) / np.maximum(r, 1e-9), 1.0)
    coords = coords * scale_arr[:, None]
    return coords / max(float(np.abs(coords).max()), 1e-6)


def compute_layout(G: Any, seed: int = 42) -> dict[str, Any]:
    """Community-seeded, degree- and edge-weighted 2D spring layout; satellites shelved below."""
    if len(G) == 0:
        return {}
    d = _deps()
    nx, np = d.nx, d.np
    comps = sorted(nx.connected_components(G), key=lambda c: (-len(c), min(c)))
    main_nodes = sorted(comps[0])
    H_main = G.subgraph(main_nodes)

    if len(H_main) >= 12:
        node_to_comm, init_pos = _communities_init(H_main, seed, 2, d)
        H_layout = _layout_graph(H_main, node_to_comm, 2, d)
        k_val = 1.48 / math.sqrt(max(len(H_layout), 1))
        main_pos = nx.spring_layout(H_layout, pos=init_pos, weight="layout_w", k=k_val, iterations=300, seed=seed)
    else:
        k_val = 1.60 / math.sqrt(max(len(H_main), 1))
        main_pos = nx.spring_layout(H_main, seed=seed, k=k_val, iterations=180, weight="weight")

    coords = _compress_and_normalize(np.array([main_pos[n] for n in main_nodes], dtype=float), np)
    pos: dict[str, Any] = {n: xy for n, xy in zip(main_nodes, coords)}

    # Pack small disconnected components in a tight horizontal shelf just below the main body
    satellites = comps[1:]
    if satellites:
        x_lo, x_hi = float(coords[:, 0].min()) * 0.90, float(coords[:, 0].max()) * 0.90
        y_base = float(coords[:, 1].min()) - 0.13
        n_sat = len(satellites)
        for idx, comp in enumerate(satellites):
            sub_nodes = sorted(comp)
            frac = (idx + 0.5) / max(n_sat, 1)
            cx = x_lo + (x_hi - x_lo) * frac
            cy = y_base - (0.042 if idx % 2 == 1 else 0.0)
            if len(sub_nodes) == 1:
                pos[sub_nodes[0]] = np.array([cx, cy])
                continue
            sub_pos = nx.spring_layout(G.subgraph(sub_nodes), seed=seed + idx + 1, iterations=50)
            sc = np.array([sub_pos[n] for n in sub_nodes], dtype=float)
            sc -= sc.mean(axis=0)
            sc = sc / max(float(np.abs(sc).max()), 1e-6) * min(0.055, 0.022 * math.sqrt(len(sub_nodes)))
            for n, xy in zip(sub_nodes, sc):
                pos[n] = np.array([cx + xy[0], cy + xy[1]])
    return pos


def compute_layout_3d(G: Any, seed: int = 42) -> dict[str, Any]:
    """Community-seeded 3D spring layout of the main connected component."""
    if len(G) == 0:
        return {}
    d = _deps()
    nx, np = d.nx, d.np
    comps = sorted(nx.connected_components(G), key=lambda c: (-len(c), min(c)))
    main_nodes = sorted(comps[0])
    H_main = G.subgraph(main_nodes)
    if len(H_main) >= 12:
        node_to_comm, init_pos = _communities_init(H_main, seed, 3, d)
        H_layout = _layout_graph(H_main, node_to_comm, 3, d)
        k_val = 1.55 / math.sqrt(max(len(H_layout), 1))
        main_pos = nx.spring_layout(
            H_layout, dim=3, pos=init_pos, weight="layout_w", k=k_val, iterations=260, seed=seed
        )
    else:
        main_pos = nx.spring_layout(H_main, dim=3, seed=seed, iterations=120, weight="weight")
    coords = _compress_and_normalize(np.array([main_pos[n] for n in main_nodes], dtype=float), np)
    return {n: xyz for n, xyz in zip(main_nodes, coords)}


def _place_labels_in_margins(
    anchors: list[tuple[str, float, float, str]], x_lo: float, x_hi: float, y_lo: float, y_hi: float
) -> list[tuple[str, float, float, float, float, str, str]]:
    """Place hub labels in the left/right outer margins with non-crossing leader lines."""
    if not anchors:
        return []
    x_mid = 0.5 * (x_lo + x_hi)
    xr = max(x_hi - x_lo, 0.5)
    yr = max(y_hi - y_lo, 0.5)
    left = [a for a in anchors if a[1] < x_mid]
    right = [a for a in anchors if a[1] >= x_mid]
    while len(left) > len(right) + 2:
        move = max(left, key=lambda a: a[1])
        left.remove(move)
        right.append(move)
    while len(right) > len(left) + 2:
        move = min(right, key=lambda a: a[1])
        right.remove(move)
        left.append(move)
    left.sort(key=lambda a: a[2], reverse=True)
    right.sort(key=lambda a: a[2], reverse=True)

    def _distribute_y(group: list[tuple[str, float, float, str]]) -> list[float]:
        n = len(group)
        if n <= 1:
            return [g[2] for g in group]
        lo = y_lo + 0.08 * yr
        hi = y_hi - 0.04 * yr
        min_gap = max(0.14 * yr, (hi - lo) / max(n, 1) * 0.72)
        ys = [g[2] for g in group]
        for _ in range(40):
            for i in range(1, n):
                if ys[i - 1] - ys[i] < min_gap:
                    mid = 0.5 * (ys[i - 1] + ys[i])
                    ys[i - 1] = mid + 0.5 * min_gap
                    ys[i] = mid - 0.5 * min_gap
            if ys[0] > hi:
                ys = [y - (ys[0] - hi) for y in ys]
            if ys[-1] < lo:
                ys = [y + (lo - ys[-1]) for y in ys]
        return ys

    x_left = x_lo - 0.055 * xr
    x_right = x_hi + 0.055 * xr
    placed = [(t, ax, ay, x_left, ly, col, "right") for (t, ax, ay, col), ly in zip(left, _distribute_y(left))]
    placed += [(t, ax, ay, x_right, ly, col, "left") for (t, ax, ay, col), ly in zip(right, _distribute_y(right))]
    return placed


def _rank_named_hubs(G: Any) -> list[str]:
    return sorted(
        G.nodes(),
        key=lambda n: (G.nodes[n]["is_named"], G.degree(n) * 2.0 + math.sqrt(G.nodes[n]["claim_support"]), n),
        reverse=True,
    )


def _legend_items(G: Any, present_groups: set[str], d: SimpleNamespace, markersize: float) -> tuple[list, list]:
    counts: dict[str, int] = defaultdict(int)
    for n in G.nodes():
        counts[G.nodes[n]["label"]] += 1
    node_items = [
        d.Line2D(
            [0], [0], marker="o", color="w", markerfacecolor=LABEL_COLORS.get(lbl, DEFAULT_COLOR),
            markeredgecolor="white", markersize=markersize, alpha=0.78, label=f"{lbl} ({cnt})",
        )
        for lbl, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    edge_items = [
        d.Line2D([0], [0], color=EDGE_STYLE_SPEC[g]["color"], lw=1.8, ls=EDGE_STYLE_SPEC[g]["ls"],
                 label=EDGE_STYLE_SPEC[g]["label"])
        for g in ("clinical", "molecular", "therapeutic")
        if g in present_groups
    ]
    return node_items, edge_items


def _draw_examples(ax_ex: Any, examples: list[dict[str, Any]], G: Any, d: SimpleNamespace, scale: float = 1.0) -> None:
    """Clearly labeled example-triple strip: subject pill → predicate pill → object pill."""
    ax_ex.set_facecolor("#F8FAFC")
    for spine in ax_ex.spines.values():
        spine.set_edgecolor("#CBD5E1")
        spine.set_linewidth(1.0)
    ax_ex.set_xticks([])
    ax_ex.set_yticks([])
    ax_ex.set_xlim(0.0, 1.0)
    ax_ex.set_ylim(0.0, 1.0)
    ax_ex.text(0.018, 0.90, "Example triples", fontsize=9.6 * scale, fontweight="bold", color="#334155",
               ha="left", va="center")
    ys_row = {1: [0.42], 2: [0.60, 0.24]}.get(len(examples), [0.67, 0.41, 0.15])
    for ex, y_row in zip(examples, ys_row):
        s_id, o_id = ex["subject"], ex["object"]
        s_lbl, o_lbl = G.nodes[s_id]["label"], G.nodes[o_id]["label"]
        s_col = LABEL_COLORS.get(s_lbl, DEFAULT_COLOR)
        o_col = LABEL_COLORS.get(o_lbl, DEFAULT_COLOR)
        n_claims = len(ex.get("claim_ids") or [])
        claim_tag = f"({n_claims} claims)" if n_claims > 1 else ("(1 claim)" if n_claims == 1 else "")
        ax_ex.text(0.338, y_row, f"{s_lbl}: {G.nodes[s_id]['display_name']}", fontsize=9.0 * scale,
                   fontweight="bold", color="#1E293B", ha="right", va="center",
                   bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor=s_col, lw=1.25), zorder=4)
        ax_ex.add_patch(d.FancyArrowPatch((0.352, y_row), (0.550, y_row),
                                          arrowstyle="-|>,head_length=6.8,head_width=4.0",
                                          color="#475569", linewidth=1.55, zorder=2))
        ax_ex.text(0.448, y_row, ex["predicate"], fontsize=8.0 * scale, fontweight="bold", color="white",
                   ha="center", va="center",
                   bbox=dict(boxstyle="round,pad=0.21", facecolor="#334155", edgecolor="white", lw=0.8), zorder=5)
        ax_ex.text(0.562, y_row, f"{o_lbl}: {G.nodes[o_id]['display_name']}", fontsize=9.0 * scale,
                   fontweight="bold", color="#1E293B", ha="left", va="center",
                   bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor=o_col, lw=1.25), zorder=4)
        if claim_tag:
            ax_ex.text(0.982, y_row, claim_tag, fontsize=8.6 * scale, color="#64748B", ha="right", va="center")


def render_hairball(
    gstats: dict[str, Any],
    output: Path,
    *,
    max_labels: int = 8,
    seed: int = 42,
    dpi: int = 200,
    preferred_triples: list[tuple[str, str, str]] | None = None,
    focus_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Render the biological entity network with margin hub labels and an example-triple strip."""
    d = _deps()
    plt = d.plt
    G = build_bio_network(gstats)
    pos = compute_layout(G, seed=seed)
    examples = select_example_triples(gstats, G, max_examples=3, preferred=preferred_triples, focus_ids=focus_ids)

    if examples:
        ex_height = 1.15 if len(examples) <= 2 else 1.65
        fig, (ax, ax_ex) = plt.subplots(
            2, 1, figsize=(10.5, 7.1 + ex_height), facecolor="white",
            gridspec_kw={"height_ratios": [6.4, ex_height], "hspace": 0.22},
        )
    else:
        fig, ax = plt.subplots(figsize=(10.5, 7.0), facecolor="white")
        ax_ex = None
    ax.set_facecolor("white")
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])

    if len(G) > 0:
        present: set[str] = set()
        for u, v, data in G.edges(data=True):
            grp = data.get("edge_group", "clinical")
            present.add(grp)
            spec = EDGE_STYLE_SPEC[grp]
            lw = (1.30 if grp == "therapeutic" else 1.10) + 0.48 * math.log1p(data["claims"])
            col = "#B85D5D" if data["neg_only"] else spec["color"]
            alpha = 0.72 if grp in ("therapeutic", "molecular") else 0.58
            ax.plot([pos[u][0], pos[v][0]], [pos[u][1], pos[v][1]], color=col, alpha=alpha, lw=lw,
                    ls=spec["ls"], zorder=1)

        nodes_sorted = sorted(G.nodes(), key=lambda n: (G.degree(n), G.nodes[n]["claim_support"], n))
        xs = [float(pos[n][0]) for n in nodes_sorted]
        ys = [float(pos[n][1]) for n in nodes_sorted]
        colors = [LABEL_COLORS.get(G.nodes[n]["label"], DEFAULT_COLOR) for n in nodes_sorted]
        sizes = [24.0 + 34.0 * math.sqrt(G.degree(n)) + 4.5 * math.sqrt(G.nodes[n]["claim_support"])
                 for n in nodes_sorted]
        ax.scatter(xs, ys, s=sizes, c=colors, edgecolors="white", linewidths=0.70, alpha=0.72, zorder=3)

        x_lo, x_hi, y_lo, y_hi = min(xs), max(xs), min(ys), max(ys)
        xr, yr = max(x_hi - x_lo, 0.5), max(y_hi - y_lo, 0.5)
        hubs: list[str] = []
        seen_display: set[str] = set()
        for n in _rank_named_hubs(G):
            disp = G.nodes[n]["display_name"].lower()
            if disp in seen_display:
                continue
            seen_display.add(disp)
            hubs.append(n)
            if len(hubs) >= max_labels:
                break
        anchors = [(G.nodes[n]["display_name"], float(pos[n][0]), float(pos[n][1]),
                    LABEL_COLORS.get(G.nodes[n]["label"], DEFAULT_COLOR)) for n in hubs]
        ax.set_xlim(x_lo - 0.42 * xr, x_hi + 0.42 * xr)
        ax.set_ylim(y_lo - 0.06 * yr, y_hi + 0.06 * yr)
        for text, ax_x, ax_y, lx, ly, col, ha in _place_labels_in_margins(anchors, x_lo, x_hi, y_lo, y_hi):
            ax.annotate(
                text, xy=(ax_x, ax_y), xytext=(lx, ly), fontsize=10.5, fontweight="bold", color="#1E293B",
                ha=ha, va="center",
                bbox=dict(boxstyle="round,pad=0.28", facecolor="white", edgecolor=col, alpha=0.96, lw=1.2),
                arrowprops=dict(arrowstyle="-", color="#64748B", lw=1.0, shrinkA=3, shrinkB=5), zorder=5,
            )

        node_items, edge_items = _legend_items(G, present, d, 8.5)
        node_leg = ax.legend(handles=node_items, loc="upper center", bbox_to_anchor=(0.5, -0.005), frameon=False,
                             fontsize=9.8, ncol=min(len(node_items), 6), columnspacing=1.1, handletextpad=0.35)
        ax.add_artist(node_leg)
        if edge_items:
            ax.legend(handles=edge_items, loc="upper center", bbox_to_anchor=(0.5, -0.068), frameon=False,
                      fontsize=9.2, ncol=len(edge_items), columnspacing=1.6, handlelength=2.4, handletextpad=0.5)

    if ax_ex is not None:
        _draw_examples(ax_ex, examples, G, d)

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi, facecolor="white", bbox_inches="tight", pad_inches=0.12)
    plt.close(fig)
    return {
        "output": str(output),
        "network_nodes": len(G),
        "network_edges": G.number_of_edges(),
        "examples": [
            f"{G.nodes[e['subject']]['display_name']} --[{e['predicate']}]--> {G.nodes[e['object']]['display_name']}"
            for e in examples
        ],
    }


def select_rotating_label_sets(H: Any, per_set: int = 8) -> tuple[list[str], list[str]]:
    """Set 1: top named hubs. Set 2: diverse named entities round-robin across ontology labels."""
    ranked = _rank_named_hubs(H)
    set1: list[str] = []
    seen_disp: set[str] = set()
    for n in ranked:
        disp = H.nodes[n]["display_name"].lower()
        if disp in seen_disp:
            continue
        seen_disp.add(disp)
        set1.append(n)
        if len(set1) >= per_set:
            break

    set1_ids = set(set1)
    by_label: dict[str, list[str]] = defaultdict(list)
    for n in ranked:
        if n in set1_ids or not H.nodes[n]["is_named"]:
            continue
        if H.nodes[n]["display_name"].lower() in seen_disp:
            continue
        by_label[H.nodes[n]["label"]].append(n)

    label_order = ["Drug", "Gene", "Pathway", "Disease", "Phenotype", "Protein"]
    cycle_labels = [lbl for lbl in label_order + sorted(set(by_label) - set(label_order)) if by_label.get(lbl)]
    set2: list[str] = []
    while len(set2) < per_set and cycle_labels:
        next_cycle: list[str] = []
        for lbl in cycle_labels:
            while by_label[lbl]:
                cand = by_label[lbl].pop(0)
                disp = H.nodes[cand]["display_name"].lower()
                if disp not in seen_disp:
                    seen_disp.add(disp)
                    set2.append(cand)
                    break
            if by_label[lbl]:
                next_cycle.append(lbl)
            if len(set2) >= per_set:
                break
        cycle_labels = next_cycle

    # Backfill when a small graph has fewer than 2 * per_set named entities
    if len(set2) < per_set:
        for n in ranked:
            if n not in set1_ids and n not in set2:
                set2.append(n)
                if len(set2) >= per_set:
                    break
    return set1, set2


def render_hairball_3d_gif(
    gstats: dict[str, Any],
    output: Path,
    *,
    n_frames: int = 80,
    fps: int = 16,
    seed: int = 42,
    dpi: int = 115,
    preview_dir: Path | None = None,
    preferred_triples: list[tuple[str, str, str]] | None = None,
    focus_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Render a 360° rotating 3D hairball GIF with fixed margin labels and tracking leader arrows."""
    d = _deps()
    plt, np = d.plt, d.np
    from mpl_toolkits.mplot3d import proj3d
    from mpl_toolkits.mplot3d.art3d import Line3DCollection

    G_full = build_bio_network(gstats)
    pos3d = compute_layout_3d(G_full, seed=seed)
    H = G_full.subgraph(list(pos3d.keys()))
    examples = select_example_triples(gstats, G_full, max_examples=3, preferred=preferred_triples,
                                      focus_ids=focus_ids)
    set1, set2 = select_rotating_label_sets(H, per_set=8)
    has_examples = bool(examples)

    fig = plt.figure(figsize=(10.5, 8.2 if has_examples else 6.8), facecolor="white", dpi=dpi)
    ax_bottom, ax_height = (0.255, 0.725) if has_examples else (0.13, 0.84)
    ax = fig.add_axes([0.21, ax_bottom, 0.58, ax_height], projection="3d", facecolor="white")
    ax.set_axis_off()
    ax.set_box_aspect((1.0, 1.0, 0.90))

    segs: dict[str, list] = defaultdict(list)
    lws: dict[str, list] = defaultdict(list)
    for u, v, data in H.edges(data=True):
        grp = data.get("edge_group", "clinical")
        segs[grp].append([pos3d[u], pos3d[v]])
        lws[grp].append((1.30 if grp == "therapeutic" else 1.10) + 0.45 * math.log1p(data["claims"]))
    for grp in ("clinical", "molecular", "therapeutic"):
        if segs[grp]:
            spec = EDGE_STYLE_SPEC[grp]
            ax.add_collection3d(Line3DCollection(
                segs[grp], colors=spec["color"], linewidths=lws[grp], linestyles=spec["ls"],
                alpha=0.72 if grp in ("therapeutic", "molecular") else 0.54,
            ))

    if len(H) > 0:
        nodes_sorted = sorted(H.nodes(), key=lambda n: (H.degree(n), H.nodes[n]["claim_support"], n))
        xyz = np.array([pos3d[n] for n in nodes_sorted])
        cols = [LABEL_COLORS.get(H.nodes[n]["label"], DEFAULT_COLOR) for n in nodes_sorted]
        sizes = [26.0 + 34.0 * math.sqrt(H.degree(n)) + 4.5 * math.sqrt(H.nodes[n]["claim_support"])
                 for n in nodes_sorted]
        ax.scatter(xyz[:, 0], xyz[:, 1], xyz[:, 2], s=sizes, c=cols, edgecolors="white", linewidths=0.70,
                   alpha=0.72, depthshade=True)
    lim = 0.72
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_zlim(-lim, lim)

    node_items, edge_items = _legend_items(H, {g for g in segs if segs[g]}, d, 8.0)
    leg_y1, leg_y2 = (0.228, 0.188) if has_examples else (0.080, 0.030)
    if node_items:
        fig.legend(handles=node_items, loc="lower center", bbox_to_anchor=(0.5, leg_y1), frameon=False,
                   fontsize=9.2, ncol=min(len(node_items), 6), columnspacing=1.0, handletextpad=0.35)
    if edge_items:
        fig.legend(handles=edge_items, loc="lower center", bbox_to_anchor=(0.5, leg_y2), frameon=False,
                   fontsize=8.8, ncol=len(edge_items), columnspacing=1.5, handlelength=2.3, handletextpad=0.45)
    if has_examples:
        _draw_examples(fig.add_axes([0.03, 0.015, 0.94, 0.155]), examples, G_full, d, scale=0.97)

    # Full-figure overlay for fixed outside-margin labels + leader arrows tracking the rotation
    ax_ov = fig.add_axes([0.0, 0.0, 1.0, 1.0], facecolor="none", zorder=20)
    ax_ov.set_xlim(0.0, 1.0)
    ax_ov.set_ylim(0.0, 1.0)
    ax_ov.set_axis_off()

    def _view(frame: int) -> None:
        azim = (frame * 360.0 / max(n_frames, 1)) % 360.0
        elev = 18.0 + 5.5 * math.sin(2.0 * math.pi * frame / max(n_frames, 1))
        ax.view_init(elev=elev, azim=azim)
        fig.canvas.draw()

    def _project_to_fig(nid: str) -> tuple[float, float]:
        p = pos3d[nid]
        x2, y2, _ = proj3d.proj_transform(float(p[0]), float(p[1]), float(p[2]), ax.get_proj())
        fx, fy = fig.transFigure.inverted().transform(ax.transData.transform((x2, y2)))
        return float(fx), float(fy)

    def _assign_slots(entity_ids: list[str], ref_frame: int) -> list[tuple[str, float, float, str, float]]:
        """Up to 4 left + 4 right fixed margin slots, ordered by projected position at `ref_frame`."""
        _view(ref_frame)
        proj = sorted(((nid, *_project_to_fig(nid)) for nid in entity_ids), key=lambda t: t[1])
        half = min(4, len(proj) // 2 + (len(proj) % 2))
        left_grp = sorted(proj[:half], key=lambda t: -t[2])
        right_grp = sorted(proj[half:], key=lambda t: -t[2])
        y_slots = [0.85, 0.67, 0.49, 0.31] if has_examples else [0.84, 0.64, 0.44, 0.24]
        out = [(nid, 0.205, sy, "right", 0.212) for (nid, _x, _y), sy in zip(left_grp, y_slots)]
        out += [(nid, 0.795, sy, "left", 0.788) for (nid, _x, _y), sy in zip(right_grp, y_slots)]
        return out

    half_frame = max(1, n_frames // 2)
    slots_set1 = _assign_slots(set1, 0)
    slots_set2 = _assign_slots(set2, half_frame) if set2 else slots_set1
    n_slots = max(len(slots_set1), len(slots_set2))
    label_artists: list[Any] = []
    arrow_artists: list[Any] = []
    for _ in range(n_slots):
        label_artists.append(ax_ov.text(
            0.5, 0.5, "", fontsize=9.2, fontweight="bold", color="#1E293B", ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor="#64748B", alpha=0.95, lw=1.15),
            zorder=25,
        ))
        arr = d.FancyArrowPatch((0.21, 0.5), (0.5, 0.5), arrowstyle="-|>,head_length=4.5,head_width=2.6",
                                color="#64748B", linewidth=0.95, alpha=0.82, shrinkA=0, shrinkB=5, zorder=22)
        ax_ov.add_patch(arr)
        arrow_artists.append(arr)

    preview_frames = {0, n_frames // 4, half_frame, (3 * n_frames) // 4} if preview_dir else set()
    if preview_dir:
        Path(preview_dir).mkdir(parents=True, exist_ok=True)

    def update(frame: int) -> list[Any]:
        _view(frame)
        active = slots_set1 if frame < half_frame else slots_set2
        for i in range(n_slots):
            if i < len(active):
                nid, lx, ly, ha, arr_x = active[i]
                tx, ty = _project_to_fig(nid)
                label_artists[i].set_visible(True)
                label_artists[i].set_position((lx, ly))
                label_artists[i].set_ha(ha)
                label_artists[i].set_text(H.nodes[nid]["display_name"])
                label_artists[i].get_bbox_patch().set_edgecolor(LABEL_COLORS.get(H.nodes[nid]["label"], DEFAULT_COLOR))
                arrow_artists[i].set_visible(True)
                arrow_artists[i].set_positions((arr_x, ly), (tx, ty))
            else:
                label_artists[i].set_visible(False)
                arrow_artists[i].set_visible(False)
        if frame in preview_frames and preview_dir is not None:
            fig.savefig(Path(preview_dir) / f"frame_{frame:02d}.png", dpi=dpi, facecolor="white")
        return label_artists + arrow_artists

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    anim = d.FuncAnimation(fig, update, frames=n_frames, interval=int(1000 / max(fps, 1)), blit=False)
    anim.save(output, writer=d.PillowWriter(fps=fps))
    plt.close(fig)
    return {
        "output": str(output),
        "network_nodes": len(H),
        "network_edges": H.number_of_edges(),
        "frames": n_frames,
        "size_bytes": output.stat().st_size,
        "set1": [H.nodes[n]["display_name"] for n in set1],
        "set2": [H.nodes[n]["display_name"] for n in set2],
    }


def render_composition(gstats: dict[str, Any], output: Path, *, dpi: int = 200) -> dict[str, Any]:
    """Nodes-by-label (log scale) and typed-edges-by-predicate horizontal bar charts."""
    plt = _deps().plt
    fig, (ax_nodes, ax_edges) = plt.subplots(
        1, 2, figsize=(15.5, 5.4), facecolor="white", gridspec_kw={"width_ratios": [1.0, 1.12], "wspace": 0.64}
    )

    def _style(ax: Any, xlabel: str) -> None:
        ax.set_xlabel(xlabel, fontsize=10.2, color="#334155", labelpad=6)
        ax.grid(axis="x", linestyle="--", alpha=0.30, color="#94A3B8")
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#CBD5E1")
        ax.spines["bottom"].set_color("#CBD5E1")

    node_items = sorted(gstats["nodes_by_label"].items(), key=lambda kv: (kv[1], kv[0]))
    n_labels = [k for k, _ in node_items]
    n_vals = [v for _, v in node_items]
    bars_n = ax_nodes.barh(n_labels, n_vals, color=[LABEL_COLORS.get(k, DEFAULT_COLOR) for k in n_labels],
                           height=0.66, alpha=0.88, edgecolor="none")
    ax_nodes.set_xscale("log")
    ax_nodes.set_xlim(0.8, (max(n_vals) if n_vals else 10) * 8.0)
    _style(ax_nodes, "Nodes (log scale)")
    ax_nodes.tick_params(axis="both", labelsize=9.6, colors="#1E293B")
    for bar, val in zip(bars_n, n_vals):
        ax_nodes.text(val * 1.16, bar.get_y() + bar.get_height() / 2, f"{val:,}", va="center", ha="left",
                      fontsize=9.2, color="#334155")

    edge_items = sorted(gstats["edges_by_predicate"].items(), key=lambda kv: (kv[1], kv[0]))
    e_labels = [k for k, _ in edge_items]
    e_vals = [v for _, v in edge_items]
    bars_e = ax_edges.barh(e_labels, e_vals, color=EDGE_BAR_COLOR, height=0.66, alpha=0.86, edgecolor="none")
    max_e = max(e_vals) if e_vals else 10
    ax_edges.set_xlim(0, max_e * 1.20)
    _style(ax_edges, "Typed biological edges")
    ax_edges.tick_params(axis="y", labelsize=8.8, colors="#1E293B")
    ax_edges.tick_params(axis="x", labelsize=9.6, colors="#1E293B")
    for bar, val in zip(bars_e, e_vals):
        ax_edges.text(val + max_e * 0.018, bar.get_y() + bar.get_height() / 2, f"{val:,}", va="center",
                      ha="left", fontsize=9.2, color="#334155")

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi, facecolor="white", bbox_inches="tight", pad_inches=0.14)
    plt.close(fig)
    return {
        "output": str(output),
        "total_nodes": gstats["total_nodes"],
        "typed_biological_edges": gstats["typed_biological_edges"],
    }


def generate_graph_overview_figures(
    repo_root: Path,
    cfg: Any = None,
    *,
    hairball_output: Path | None = None,
    composition_output: Path | None = None,
    gif_output: Path | None = None,
    gif_only: bool = False,
    gif_frames: int = 80,
    gif_fps: int = 16,
    max_labels: int = 8,
    seed: int = 42,
    dpi: int = 200,
) -> dict[str, Any]:
    """Render the README graph figures (and optionally the Pages GIF) from the repository files."""
    from khepri.core.stats import compute_graph_stats, has_graph_inputs

    root = Path(repo_root)
    if not has_graph_inputs(root):
        return {"skipped": True, "reason": "no_graph_schemas"}
    gstats = compute_graph_stats(root)
    if not gstats["total_nodes"]:
        return {"skipped": True, "reason": "empty_graph"}
    _deps()  # fail early with the install hint
    focus = focus_entity_ids(cfg, gstats)
    out: dict[str, Any] = {}
    if not gif_only:
        out["hairball"] = render_hairball(
            gstats, hairball_output or root / HAIRBALL_PNG, max_labels=max_labels, seed=seed, dpi=dpi,
            focus_ids=focus,
        )
        out["composition"] = render_composition(gstats, composition_output or root / COMPOSITION_PNG, dpi=dpi)
    if gif_output is not None:
        if gstats["typed_biological_edges"]:
            out["gif"] = render_hairball_3d_gif(
                gstats, gif_output, n_frames=gif_frames, fps=gif_fps, seed=seed, focus_ids=focus
            )
        else:
            out["gif"] = {"skipped": True, "reason": "no_typed_biological_edges"}
    return out
