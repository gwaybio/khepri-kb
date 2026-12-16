"""Core runtime modules for Khepri-KB."""
from khepri.core.graph_builder import BuildError, load_inputs, make_plan, run_build_graph
from khepri.core.ids import generate_pending_id, reserve_claim_id, reserve_rejection_id
from khepri.core.lookups import normalize_pmid, search_pmid, verify_pmid
from khepri.core.pages import build_site, make_favicon_data_uri
from khepri.core.plots import (
    classify_paper_scope,
    generate_all_literature_plots,
    load_processed_papers,
    plot_access_by_year_stacked,
    plot_fields_cdf,
    plot_papers_by_year_cdf,
    resolve_paper_access,
    resolve_paper_fields,
)
from khepri.core.queue import (
    append_run_log,
    dedup_pmids,
    format_extractor_issue,
    list_ready_issues,
    log_run_and_push,
    push_worktree,
    queue_cited_pmids,
    record_processed,
)
from khepri.core.stats import collect_stats, update_readme_stats
from khepri.core.validator import check_claim_folders, run_repo_validation

__all__ = [
    "BuildError",
    "append_run_log",
    "build_site",
    "check_claim_folders",
    "classify_paper_scope",
    "collect_stats",
    "dedup_pmids",
    "format_extractor_issue",
    "generate_all_literature_plots",
    "generate_pending_id",
    "list_ready_issues",
    "load_inputs",
    "load_processed_papers",
    "log_run_and_push",
    "make_favicon_data_uri",
    "make_plan",
    "normalize_pmid",
    "plot_access_by_year_stacked",
    "plot_fields_cdf",
    "plot_papers_by_year_cdf",
    "push_worktree",
    "queue_cited_pmids",
    "record_processed",
    "reserve_claim_id",
    "reserve_rejection_id",
    "resolve_paper_access",
    "resolve_paper_fields",
    "run_build_graph",
    "run_repo_validation",
    "search_pmid",
    "update_readme_stats",
    "verify_pmid",
]
