"""Declarative configuration loader and schema for `khepri.yaml`."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CONFIG_FILENAME = "khepri.yaml"
GRAPH_BACKENDS = ("neo4j", "ladybug")
GRAPH_BACKEND_CHOICES = (*GRAPH_BACKENDS, "both")

DEFAULT_ROLES: list[dict[str, str]] = [
    {
        "role": "orchestrator",
        "name": "Orchestrator",
        "handle": "orchestrator",
        "tag": "ORCHESTRATOR",
        "description": "Owns the GitHub issue board, routes work across stages, and audits pipeline state",
    },
    {
        "role": "extractor",
        "name": "Extractor",
        "handle": "extractor",
        "tag": "EXTRACTOR",
        "description": "Reads primary literature and extracts falsifiable claims with verbatim quotes (FETA Stage 1)",
    },
    {
        "role": "grounder",
        "name": "Grounder",
        "handle": "grounder",
        "tag": "GROUNDER",
        "description": "Grounds extracted entities and triples to canonical ontology CURIEs via RTX-KG2/OLS4/SRI (FETA Stage 2)",
    },
    {
        "role": "verifier",
        "name": "Verifier",
        "handle": "verifier",
        "tag": "VERIFIER",
        "description": "Independently fact-checks flagged claims against tables, figures, scans, and errata (read-only)",
    },
    {
        "role": "curator",
        "name": "Curator",
        "handle": "curator",
        "tag": "CURATOR",
        "description": "Performs PI-level accept/reject curation (C####+ / R####+) and schema rulings",
    },
    {
        "role": "statistician",
        "name": "Statistician",
        "handle": "statistician",
        "tag": "STATISTICIAN",
        "description": "Derives evidence-graded Assertions with scope and categorical verdicts from accepted claims",
    },
    {
        "role": "assertion_curator",
        "name": "Assertion Curator",
        "handle": "assertion-curator",
        "tag": "ASSERTION_CURATOR",
        "description": "Independently curates derived Assertions (accept, return, reject, deduplicate)",
    },
    {
        "role": "graph_builder",
        "name": "Graph Builder",
        "handle": "graph-builder",
        "tag": "GRAPH",
        "description": "Deterministically rebuilds and validates the LadybugDB knowledge graph from accepted claims, assertions, and seeds",
    },
    {
        "role": "infra_engineer",
        "name": "Infra Engineer",
        "handle": "infra-engineer",
        "tag": "INFRA",
        "description": "Maintains claim validators, lookup utilities, seeds, and local databases",
    },
    {
        "role": "devops",
        "name": "DevOps",
        "handle": "devops",
        "tag": "DEVOPS",
        "description": "Maintains GitHub Actions workflows, hooks, stats/Pages automation, and agent harness PRs",
    },
]


def _slugify_handle(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "agent"


@dataclass
class AgentRole:
    role: str
    name: str
    handle: str
    tag: str
    description: str

    def git_name(self, project_slug: str) -> str:
        return f"{self.name} ({project_slug})"

    def git_email(self, bot_domain: str) -> str:
        return f"{self.handle}@{bot_domain}"


@dataclass
class TimelineMilestone:
    year: int
    label: str


@dataclass
class ScopeDriftConfig:
    threshold_pct: float = 15.0
    bin_size: int = 100
    core_mesh: list[str] = field(default_factory=list)
    core_keywords: list[str] = field(default_factory=list)
    overlap_terms: list[str] = field(default_factory=list)


@dataclass
class DiseaseConfig:
    name: str
    short_name: str
    mondo_id: str = ""
    omim_id: str = ""
    summary: str = ""
    pubmed_query: str = ""  # PubMed query that defines the disease literature (for coverage stats)
    core_genes: list[str] = field(default_factory=list)
    seed_pmids: list[str] = field(default_factory=list)
    milestones: list[TimelineMilestone] = field(default_factory=list)
    scope_drift: ScopeDriftConfig = field(default_factory=ScopeDriftConfig)


@dataclass
class ProjectConfig:
    slug: str
    github_repo: str
    pi_name: str
    pi_email: str
    pi_github: str
    bot_domain: str = ""
    graph_backend: str = "ladybug"  # "ladybug" (embedded single-file .lbug), "neo4j" (server), or "both"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    default_concurrency: int = 4
    oa_only: bool = True
    include_verifier: bool = True
    khepri_spec: str = "khepri-kb @ git+https://github.com/gwaybio/khepri-kb.git"
    # False when khepri.yaml predates project.graph_backend (now LadybugDB; refresh warns)
    graph_backend_explicit: bool = field(default=True, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not self.bot_domain:
            self.bot_domain = f"{self.slug}.bot"
        if self.graph_backend not in GRAPH_BACKEND_CHOICES:
            raise ValueError(
                f"project.graph_backend must be one of {GRAPH_BACKEND_CHOICES}, got {self.graph_backend!r}"
            )
        self.pi_github = self.pi_github.lstrip("@")

    @property
    def graph_backends(self) -> list[str]:
        """The graph databases this repository builds: one or both of neo4j / ladybug."""
        return list(GRAPH_BACKENDS) if self.graph_backend == "both" else [self.graph_backend]

    @property
    def default_build_backend(self) -> str:
        """Backend `khepri build-graph` builds without --backend: LadybugDB unless only Neo4j is configured."""
        return "ladybug" if "ladybug" in self.graph_backends else "neo4j"


@dataclass
class KhepriConfig:
    project: ProjectConfig
    disease: DiseaseConfig
    agents: dict[str, AgentRole] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Fill any missing default roles while preserving user overrides
        filled: dict[str, AgentRole] = {}
        for spec in DEFAULT_ROLES:
            rkey = spec["role"]
            if rkey in self.agents:
                filled[rkey] = self.agents[rkey]
            else:
                filled[rkey] = AgentRole(**spec)
        self.agents = filled

    def agent(self, role: str) -> AgentRole:
        if role not in self.agents:
            raise KeyError(f"Unknown Khepri role {role!r}; valid roles: {sorted(self.agents)}")
        return self.agents[role]

    def ordered_agents(self) -> list[AgentRole]:
        return [self.agents[spec["role"]] for spec in DEFAULT_ROLES]

    @property
    def coauthor_trailer(self) -> str:
        return f"Co-authored-by: {self.project.pi_name} <{self.project.pi_email}>"

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "project": {
                "slug": self.project.slug,
                "github_repo": self.project.github_repo,
                "bot_domain": self.project.bot_domain,
                "graph_backend": self.project.graph_backend,
                "pi_name": self.project.pi_name,
                "pi_email": self.project.pi_email,
                "pi_github": self.project.pi_github,
                "neo4j_uri": self.project.neo4j_uri,
                "neo4j_user": self.project.neo4j_user,
                "default_concurrency": self.project.default_concurrency,
                "oa_only": self.project.oa_only,
                "include_verifier": self.project.include_verifier,
                "khepri_spec": self.project.khepri_spec,
            },
            "disease": {
                "name": self.disease.name,
                "short_name": self.disease.short_name,
                "mondo_id": self.disease.mondo_id,
                "omim_id": self.disease.omim_id,
                "summary": self.disease.summary,
                "pubmed_query": self.disease.pubmed_query,
                "core_genes": list(self.disease.core_genes),
                "seed_pmids": list(self.disease.seed_pmids),
                "milestones": [{"year": m.year, "label": m.label} for m in self.disease.milestones],
                "scope_drift": {
                    "threshold_pct": self.disease.scope_drift.threshold_pct,
                    "bin_size": self.disease.scope_drift.bin_size,
                    "core_mesh": list(self.disease.scope_drift.core_mesh),
                    "core_keywords": list(self.disease.scope_drift.core_keywords),
                    "overlap_terms": list(self.disease.scope_drift.overlap_terms),
                },
            },
            "agents": {
                a.role: {
                    "name": a.name,
                    "handle": a.handle,
                    "tag": a.tag,
                    "description": a.description,
                }
                for a in self.ordered_agents()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KhepriConfig:
        proj_raw = data.get("project") or {}
        dis_raw = data.get("disease") or {}
        agents_raw = data.get("agents") or {}

        for req in ("slug", "github_repo", "pi_name", "pi_email", "pi_github"):
            if not str(proj_raw.get(req) or "").strip():
                raise ValueError(f"khepri.yaml missing required project.{req}")
        for req in ("name", "short_name"):
            if not str(dis_raw.get(req) or "").strip():
                raise ValueError(f"khepri.yaml missing required disease.{req}")

        project = ProjectConfig(
            slug=str(proj_raw["slug"]).strip(),
            github_repo=str(proj_raw["github_repo"]).strip(),
            pi_name=str(proj_raw["pi_name"]).strip(),
            pi_email=str(proj_raw["pi_email"]).strip(),
            pi_github=str(proj_raw["pi_github"]).strip(),
            bot_domain=str(proj_raw.get("bot_domain") or "").strip(),
            # LadybugDB is the default, including for configs written before the key existed.
            graph_backend=str(proj_raw.get("graph_backend") or "ladybug").strip().lower(),
            graph_backend_explicit=bool(proj_raw.get("graph_backend")),
            neo4j_uri=str(proj_raw.get("neo4j_uri") or "bolt://localhost:7687").strip(),
            neo4j_user=str(proj_raw.get("neo4j_user") or "neo4j").strip(),
            default_concurrency=int(proj_raw.get("default_concurrency", 4)),
            oa_only=bool(proj_raw.get("oa_only", True)),
            include_verifier=bool(proj_raw.get("include_verifier", True)),
            khepri_spec=str(
                proj_raw.get("khepri_spec")
                or "khepri-kb @ git+https://github.com/gwaybio/khepri-kb.git"
            ).strip(),
        )

        sd_raw = dis_raw.get("scope_drift") or {}
        scope_drift = ScopeDriftConfig(
            threshold_pct=float(sd_raw.get("threshold_pct", 15.0)),
            bin_size=int(sd_raw.get("bin_size", 100)),
            core_mesh=[str(x) for x in (sd_raw.get("core_mesh") or [])],
            core_keywords=[str(x) for x in (sd_raw.get("core_keywords") or [])],
            overlap_terms=[str(x) for x in (sd_raw.get("overlap_terms") or [])],
        )
        milestones = [
            TimelineMilestone(year=int(m["year"]), label=str(m["label"]))
            for m in (dis_raw.get("milestones") or [])
            if isinstance(m, dict) and "year" in m and "label" in m
        ]
        disease = DiseaseConfig(
            name=str(dis_raw["name"]).strip(),
            short_name=str(dis_raw["short_name"]).strip(),
            mondo_id=str(dis_raw.get("mondo_id") or "").strip(),
            omim_id=str(dis_raw.get("omim_id") or "").strip(),
            summary=str(dis_raw.get("summary") or "").strip(),
            pubmed_query=str(dis_raw.get("pubmed_query") or "").strip(),
            core_genes=[str(g) for g in (dis_raw.get("core_genes") or [])],
            seed_pmids=[str(p) for p in (dis_raw.get("seed_pmids") or [])],
            milestones=milestones,
            scope_drift=scope_drift,
        )

        agents: dict[str, AgentRole] = {}
        defaults_by_role = {d["role"]: d for d in DEFAULT_ROLES}
        for role_key, base in defaults_by_role.items():
            ov = agents_raw.get(role_key)
            if isinstance(ov, str) and ov.strip():
                name = ov.strip()
                handle = _slugify_handle(name)
                tag = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_") or base["tag"]
                agents[role_key] = AgentRole(
                    role=role_key,
                    name=name,
                    handle=handle,
                    tag=tag,
                    description=base["description"],
                )
            elif isinstance(ov, dict):
                name = str(ov.get("name") or base["name"]).strip()
                handle = str(ov.get("handle") or (_slugify_handle(name) if "name" in ov else base["handle"])).strip()
                tag = str(
                    ov.get("tag")
                    or (re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_") if "name" in ov else base["tag"])
                ).strip()
                desc = str(ov.get("description") or base["description"]).strip()
                agents[role_key] = AgentRole(
                    role=role_key, name=name, handle=handle, tag=tag, description=desc
                )
            else:
                agents[role_key] = AgentRole(**base)

        return cls(project=project, disease=disease, agents=agents)


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the nearest ancestor directory containing `khepri.yaml`."""
    cur = (start or Path.cwd()).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / CONFIG_FILENAME).is_file():
            return candidate
    raise FileNotFoundError(
        f"Could not find {CONFIG_FILENAME} in {cur} or any parent directory."
    )


def load_config(repo_root: Path | None = None) -> KhepriConfig:
    root = (repo_root.resolve() if repo_root else find_repo_root())
    cfg_path = root / CONFIG_FILENAME if root.is_dir() else root
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return KhepriConfig.from_dict(data)


def save_config(cfg: KhepriConfig, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Khepri-KB configuration — single source of truth for this disease knowledge base.\n"
        "# Rename any agent under `agents:` and re-run `khepri init --refresh` to propagate.\n\n"
    )
    dest.write_text(header + yaml.safe_dump(cfg.to_dict(), sort_keys=False), encoding="utf-8")
    return dest
