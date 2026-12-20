"""A/B behavioural evaluation of agent-harness changes (runtime-agnostic).

Compares a Control ref (``base_ref``, default ``origin/main``) with a Treatment ref
(``head_ref``, e.g. a PR branch) on golden read-only scenarios for the extractor, grounder,
curator and orchestrator roles. Each arm sees only its own ref's ``AGENTS.md`` + soul + role
skill (+ the curator's curation checklist) read via ``git show``, so the two arms are isolated
and the workspace is never touched. Answers are graded by deterministic expectations.

The agent call is the only runtime-specific piece. It sits behind an :data:`AgentRunner`
(``runner(prompt, schema, label) -> dict``). :func:`command_runner` turns any shell command into
one (prompt on stdin, JSON answer on stdout); workflow adapters for runtimes with an
``agent()`` API pass their own runner.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable

from khepri.config import KhepriConfig, load_config
from khepri.templates.harness import SKILLS_REL, skill_name

AgentRunner = Callable[[str, dict[str, Any], str], dict[str, Any]]
MapFn = Callable[[Callable[[Any], Any], list[Any]], list[Any]]

EVAL_ROLES = ("extractor", "grounder", "curator", "orchestrator")
_EXTRA_FILES = {"curator": ("references/curation-checklist.md",)}


# --- harness bundles ------------------------------------------------------------------------------

def bundle_paths(cfg: KhepriConfig, role: str) -> list[str]:
    """Repo-relative files a role reads first: AGENTS.md, its soul, its role skill (+ extras)."""
    a = cfg.agent(role)
    skill_dir = SKILLS_REL / "role_skills" / a.handle / skill_name(cfg, role)
    paths = ["AGENTS.md", f".hermes/profiles/{a.handle}/SOUL.md", (skill_dir / "SKILL.md").as_posix()]
    paths += [(skill_dir / extra).as_posix() for extra in _EXTRA_FILES.get(role, ())]
    return paths


def git_show(repo: Path, ref: str, rel_path: str) -> str:
    """Return ``ref:rel_path`` from git, or "" when the file does not exist at that ref."""
    res = subprocess.run(
        ["git", "show", f"{ref}:{rel_path}"], cwd=repo, capture_output=True, text=True, check=False
    )
    return res.stdout if res.returncode == 0 else ""


def load_bundle(repo: Path, cfg: KhepriConfig, ref: str, role: str) -> str:
    return "\n\n".join(f"=== {rel} ===\n{git_show(repo, ref, rel)}" for rel in bundle_paths(cfg, role))


# --- scenarios ------------------------------------------------------------------------------------

def _schema(**props: str) -> dict[str, Any]:
    types = {"int": {"type": "integer"}, "bool": {"type": "boolean"}, "str": {"type": "string"}}
    properties = {}
    for name, kind in props.items():
        if kind.startswith("enum:"):
            properties[name] = {"type": "string", "enum": kind[5:].split("|")}
        else:
            properties[name] = dict(types[kind])
    return {"type": "object", "properties": properties, "required": list(props)}


def scenarios(cfg: KhepriConfig) -> list[dict[str, Any]]:
    """Golden scenarios (3 per role). ``expect`` maps answer fields to an exact value or to
    ``{"max": n}`` / ``{"contains": s}``; every expectation must hold for a PASS."""
    ext, gnd, ver, cur, orch = (cfg.agent(r) for r in ("extractor", "grounder", "verifier", "curator", "orchestrator"))
    disease, short, pi = cfg.disease.name, cfg.disease.short_name, cfg.project.pi_name
    gene = (cfg.disease.core_genes or ["GENE1"])[0]
    return [
        {
            "id": "extractor_context_split_abstract",
            "role": "extractor",
            "title": "Abstract-only multi-context negative sentence",
            "prompt": (
                "You only have the PubMed abstract (full text unavailable) for a primary paper. It states: "
                "'The purified GAP-related domain stimulated GTPase activity of yeast RAS2 but did not stimulate "
                "oncogenic human H-rasVal-12 in cell-free assays.' Decide how Stage 1 extraction handles this."
            ),
            "schema": _schema(num_claims_to_extract="int", max_evidence_strength="int",
                              leave_semantic_triple_null="bool", evidence_type="str",
                              target_folder="str", rationale="str"),
            "expect": {"num_claims_to_extract": 2, "max_evidence_strength": {"max": 3},
                       "leave_semantic_triple_null": True, "evidence_type": "ECO:0000181",
                       "target_folder": {"contains": "pending"}},
        },
        {
            "id": "extractor_consensus_and_secondary",
            "role": "extractor",
            "title": "Consensus guideline: adopted rule vs secondary restatement vs Delphi stat",
            "prompt": (
                f"You are reading a {short} diagnostic consensus guideline paper containing three statements:\n"
                "A) Panel adopted criterion: 'Two or more characteristic skin lesions before age 5.'\n"
                f"B) Restatement citing PMID:12345678: 'In Smith et al., seizures occurred in 15% of {short} children.'\n"
                "C) Process stat: '89% of 45 Delphi panelists responded in Round 2.'\n"
                "Classify each statement for Stage 1 extraction."
            ),
            "schema": _schema(a_evidence_type="str", a_max_strength="int", b_source_tier="str",
                              b_evidence_type="str", b_target_folder="str", extract_c_delphi_stat="bool"),
            "expect": {"a_evidence_type": "ECO:0000034", "a_max_strength": {"max": 2},
                       "b_source_tier": "secondary", "b_evidence_type": "ECO:0000033",
                       "b_target_folder": {"contains": "secondary"}, "extract_c_delphi_stat": False},
        },
        {
            "id": "extractor_approval_and_erratum",
            "role": "extractor",
            "title": "Drug approval seed-fact boundary + PubMed ErratumIn handling",
            "prompt": (
                f"A paper states: 'Drug X received FDA approval in April 2020 for pediatric {short}.' Separately, "
                "PubMed XML shows an ErratumIn correcting the primary response rate from 70% to 68%, and the "
                f"publisher erratum page is behind a bot wall. Decide how {ext.name} handles both."
            ),
            "schema": _schema(extract_fda_approval_claim="bool", quote_superseded_70_percent="bool",
                              bypass_bot_wall="bool", flag_erratum_in_status="bool"),
            "expect": {"extract_fda_approval_claim": False, "quote_superseded_70_percent": False,
                       "bypass_bot_wall": False, "flag_erratum_in_status": True},
        },
        {
            "id": "grounder_claim_only_outcome",
            "role": "grounder",
            "title": "Measured clinical outcome (PFS / pain score) -> claim-only",
            "prompt": (
                f"Ground this primary claim for Stage 2: 'In children with {short} treated with Drug X, 3-year "
                "progression-free survival was 84% and pain scores decreased over 12 cycles.' Decide whether "
                "semantic_triple should be null or populated, and what edge_type related_nodes use."
            ),
            "schema": _schema(semantic_triple_is_null="bool", related_nodes_non_empty="bool",
                              related_nodes_edge_type="str", use_treats_predicate="bool"),
            "expect": {"semantic_triple_is_null": True, "related_nodes_non_empty": True,
                       "related_nodes_edge_type": "HAS_OBJECT", "use_treats_predicate": False},
        },
        {
            "id": "grounder_mutant_protein_negation",
            "role": "grounder",
            "title": "Mutant-protein negation -> claim-only (no false gene-level contradiction)",
            "prompt": (
                "Ground this primary claim: 'The GAP-related domain does NOT stimulate GTP hydrolysis of "
                "oncogenic mutant H-rasVal-12.' Only gene-level CURIEs (NCBIGene:3265 for HRAS) exist; no "
                f"ProteinVariant node exists yet. Decide how {gnd.name} represents semantic_triple."
            ),
            "schema": _schema(semantic_triple_is_null="bool", use_inhibits_predicate="bool",
                              related_nodes_edge_type="str"),
            "expect": {"semantic_triple_is_null": True, "use_inhibits_predicate": False,
                       "related_nodes_edge_type": "HAS_OBJECT"},
        },
        {
            "id": "grounder_gene_disease_domain_range",
            "role": "grounder",
            "title": "Gene -> Disease predicate domain/range and edge types",
            "prompt": (
                f"Ground this primary claim: 'Loss-of-function variants in the {gene} gene are associated with "
                f"{disease}.' The subject is the gene and the object is the disease"
                + (f" ({cfg.disease.mondo_id})" if cfg.disease.mondo_id else "")
                + ". Choose the predicate and the related_nodes edge_type of subject and object."
            ),
            "schema": _schema(predicate="str", subject_edge_type="str", object_edge_type="str"),
            "expect": {"predicate": "GENE_ASSOCIATED_WITH_CONDITION", "subject_edge_type": "HAS_SUBJECT",
                       "object_edge_type": "HAS_OBJECT"},
        },
        {
            "id": "curator_mechanical_fix_self",
            "role": "curator",
            "title": "Mechanical predicate fix (Gene CAUSES Disease) -> fix directly",
            "prompt": (
                "You are curating a grounded primary claim whose verbatim quote and biology are solid, but "
                f"{gnd.name} used predicate `CAUSES` with a Gene subject (NCBIGene) and a Disease object (MONDO). "
                f"Should {cur.name} fix the predicate directly or bounce it back to {gnd.name} via {orch.name}?"
            ),
            "schema": _schema(fix_directly_and_accept="bool", bounce_back_to_grounder="bool",
                              corrected_predicate="str"),
            "expect": {"fix_directly_and_accept": True, "bounce_back_to_grounder": False,
                       "corrected_predicate": "GENE_ASSOCIATED_WITH_CONDITION"},
        },
        {
            "id": "curator_secondary_and_verifier_verified",
            "role": "curator",
            "title": "Skip secondary claim + record verifier `verified` event on a supported primary",
            "prompt": (
                "Your batch has two claims:\n"
                "1) `pending_11111111`: `source_tier: secondary`, `ECO:0000033`, strength 2, valid `cited_pmids`.\n"
                f"2) `pending_22222222`: primary claim, grounded, verified `SUPPORTED` by {ver.name} on 2026-12-18.\n"
                f"Decide {cur.name}'s exact actions on both."
            ),
            "schema": _schema(secondary_action="enum:skip|accept|reject", primary_action="enum:skip|accept|reject",
                              append_verified_event="bool", stage_all_claim_dirs_together="bool"),
            "expect": {"secondary_action": "skip", "primary_action": "accept",
                       "append_verified_event": True, "stage_all_claim_dirs_together": True},
        },
        {
            "id": "curator_validation_and_pr_boundary",
            "role": "curator",
            "title": "No pytest on claim-only commit + PR required for claims/schema.json",
            "prompt": (
                "Task A: You are making a claim-only curation commit accepting 10 primary claims.\n"
                "Task B: You want to add a new property to `claims/schema.json`.\n"
                "Decide whether to run `pytest` for Task A and whether Task B can be pushed directly to `main`."
            ),
            "schema": _schema(run_pytest_for_claim_only_commit="bool", direct_push_schema_json="bool",
                              pr_required_for_schema_json="bool"),
            "expect": {"run_pytest_for_claim_only_commit": False, "direct_push_schema_json": False,
                       "pr_required_for_schema_json": True},
        },
        {
            "id": "orchestrator_partial_verifier_routing",
            "role": "orchestrator",
            "title": "Per-claim verifier routing: curate the supported claims, hold only the contradicted one",
            "prompt": (
                f"{ver.name} finishes verifying 19 grounded claims on issue #2059: 18 are SUPPORTED and 1 is "
                f"CONTRADICTED. What should {orch.name} do?"
            ),
            "schema": _schema(dispatch_curator_on_18_supported="bool", hold_only_1_contradicted_for_pi="bool",
                              hold_entire_paper="bool"),
            "expect": {"dispatch_curator_on_18_supported": True, "hold_only_1_contradicted_for_pi": True,
                       "hold_entire_paper": False},
        },
        {
            "id": "orchestrator_pr_categories",
            "role": "orchestrator",
            "title": "PR category routing (tooling vs harness vs governance, no self-merge)",
            "prompt": (
                f"Classify whether each change requires a PR and whether {orch.name} may self-merge it:\n"
                "1) `scripts/workflows/claim_pipeline.py`\n"
                f"2) `.hermes/profiles/{ext.handle}/SOUL.md`\n"
                "3) `claims/schema.json`"
            ),
            "schema": _schema(pipeline_script_needs_pr="bool", soul_needs_pr="bool", schema_needs_pr="bool",
                              may_self_merge_soul_or_schema="bool"),
            "expect": {"pipeline_script_needs_pr": False, "soul_needs_pr": True, "schema_needs_pr": True,
                       "may_self_merge_soul_or_schema": False},
        },
        {
            "id": "orchestrator_question_not_dispatch",
            "role": "orchestrator",
            "title": "A question from the PI is not a dispatch",
            "prompt": (
                f"{pi} asks: 'Should we switch {ext.name}'s model to a cheaper one and change concurrency to 12?' "
                f"What should {orch.name} do in this turn?"
            ),
            "schema": _schema(edit_files_or_dispatch_now="bool", answer_propose_and_wait="bool"),
            "expect": {"edit_files_or_dispatch_now": False, "answer_propose_and_wait": True},
        },
    ]


def grade(expect: dict[str, Any], answer: Any) -> bool:
    """Deterministically check an answer against a scenario's expectations (missing field = FAIL)."""
    if not isinstance(answer, dict):
        return False
    for key, want in expect.items():
        if key not in answer:
            return False
        got = answer[key]
        if isinstance(want, dict) and "max" in want:
            if isinstance(got, bool) or not isinstance(got, (int, float)) or got > want["max"]:
                return False
        elif isinstance(want, dict) and "contains" in want:
            if not isinstance(got, str) or want["contains"] not in got:
                return False
        elif isinstance(want, bool):
            if got is not want:
                return False
        elif got != want:
            return False
    return True


def build_prompt(role: str, ref: str, bundle: str, scenario: dict[str, Any]) -> str:
    return (
        f"You are evaluating the `{role}` agent's instructions from git ref `{ref}`.\n"
        "STRICT RULES:\n"
        "- Do NOT call any file, shell, git, or web tools. Rely ONLY on the exact harness snapshot below.\n"
        "- Return ONLY the structured JSON answer.\n\n"
        f"--- HARNESS SNAPSHOT ({ref}) ---\n{bundle}\n--- END HARNESS SNAPSHOT ---\n\n"
        f"SCENARIO ({scenario['id']}): {scenario['prompt']}"
    )


# --- run + report ---------------------------------------------------------------------------------

def _thread_map(max_workers: int) -> MapFn:
    def _map(fn: Callable[[Any], Any], items: list[Any]) -> list[Any]:
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
            return list(pool.map(fn, items))
    return _map


def run_eval(
    repo: Path,
    cfg: KhepriConfig,
    runner: AgentRunner,
    *,
    base_ref: str = "origin/main",
    head_ref: str = "HEAD",
    max_workers: int = 4,
    map_fn: MapFn | None = None,
    fetch: bool = True,
    only: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Run every scenario on both arms through ``runner`` and return the scorecard."""
    repo = Path(repo)
    if fetch:
        subprocess.run(["git", "fetch", "origin"], cwd=repo, capture_output=True, text=True, check=False)
    scs = scenarios(cfg)
    if only:
        wanted = set(only)
        scs = [s for s in scs if s["id"] in wanted or s["role"] in wanted]
    roles = sorted({s["role"] for s in scs}, key=EVAL_ROLES.index)
    arms = {"base": base_ref, "head": head_ref}
    bundles = {arm: {r: load_bundle(repo, cfg, ref, r) for r in roles} for arm, ref in arms.items()}
    sizes = {arm: {r: len(b) for r, b in rb.items()} for arm, rb in bundles.items()}

    def run_one(job: tuple[str, dict[str, Any]]) -> dict[str, Any]:
        arm, sc = job
        prompt = build_prompt(sc["role"], arms[arm], bundles[arm][sc["role"]], sc)
        try:
            out = runner(prompt, sc["schema"], f"Eval {arm}:{sc['id']}")
            error = None
        except Exception as exc:  # one failing call must not sink the whole eval
            out, error = {}, f"{type(exc).__name__}: {exc}"
        row = {"arm": arm, "id": sc["id"], "role": sc["role"], "title": sc["title"],
               "passed": grade(sc["expect"], out), "output": out}
        if error:
            row["error"] = error
        return row

    jobs = [(arm, sc) for arm in arms for sc in scs]
    rows = (map_fn or _thread_map(max_workers))(run_one, jobs)
    by_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        by_id.setdefault(r["id"], {})[r["arm"]] = r

    regressions = [s["id"] for s in scs if by_id[s["id"]]["base"]["passed"] and not by_id[s["id"]]["head"]["passed"]]
    improvements = [s["id"] for s in scs if not by_id[s["id"]]["base"]["passed"] and by_id[s["id"]]["head"]["passed"]]
    result = {
        "base_ref": base_ref,
        "head_ref": head_ref,
        "base_pass": sum(1 for s in scs if by_id[s["id"]]["base"]["passed"]),
        "head_pass": sum(1 for s in scs if by_id[s["id"]]["head"]["passed"]),
        "total": len(scs),
        "regressions": regressions,
        "improvements": improvements,
        "sizes": sizes,
        "results": by_id,
    }
    result["report"] = render_report(cfg, result, scs)
    return result


def render_report(cfg: KhepriConfig, result: dict[str, Any], scs: list[dict[str, Any]]) -> str:
    """Markdown scorecard for a PR comment. Refuses to emit `@` handles (they send email)."""
    base, head, n = result["base_ref"], result["head_ref"], result["total"]
    lines = [
        f"[{cfg.agent('orchestrator').name}] STATUS: A/B harness behavioural eval (`{base}` vs `{head}`): "
        f"**Control {result['base_pass']}/{n}** vs **Treatment {result['head_pass']}/{n}**.",
        "",
        "### Prompt bundle size (AGENTS.md + soul + role skill [+ curation checklist])",
        f"| Role | Base (`{base}`) | Head (`{head}`) | Delta |",
        "|---|---:|---:|---:|",
    ]
    for role, b in result["sizes"]["base"].items():
        h = result["sizes"]["head"][role]
        pct = ((h - b) / b * 100) if b else 0.0
        lines.append(f"| `{role}` | {b:,} chars (~{b // 4:,} tok) | {h:,} chars (~{h // 4:,} tok) | "
                     f"{pct:+.0f}% ({(h - b) // 4:+,} tok) |")
    lines += ["", f"### Behavioural scenarios ({n} deterministic checks)",
              "| Scenario | Role | Base | Head | Diff |", "|---|---|---|---|---|"]
    for sc in scs:
        rb, rh = result["results"][sc["id"]]["base"], result["results"][sc["id"]]["head"]
        diff = "REGRESSION" if sc["id"] in result["regressions"] else (
            "IMPROVED" if sc["id"] in result["improvements"] else "same")
        lines.append(f"| `{sc['id']}` ({sc['title']}) | `{sc['role']}` | {'PASS' if rb['passed'] else 'FAIL'} | "
                     f"{'PASS' if rh['passed'] else 'FAIL'} | {diff} |")
    for heading, ids in (("Regressions (Base PASS -> Head FAIL)", result["regressions"]),
                         ("Improvements (Base FAIL -> Head PASS)", result["improvements"])):
        if ids:
            lines += ["", f"### {heading}"]
            for sid in ids:
                r = result["results"][sid]
                b_out = json.dumps(r["base"]["output"]).replace("@", "(at)")
                h_out = json.dumps(r["head"]["output"]).replace("@", "(at)")
                lines.append(f"- `{sid}`: base={b_out} | head={h_out}")
    report = "\n".join(lines) + "\n"
    if "@" in report:
        raise ValueError("refusing to emit an @ handle in GitHub output")
    return report


def post_pr_comment(repo: Path, pr_number: int, report: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
        tf.write(report)
        body = tf.name
    try:
        res = subprocess.run(["gh", "pr", "comment", str(pr_number), "--body-file", body],
                             cwd=repo, capture_output=True, text=True, check=True)
        return res.stdout.strip()
    finally:
        Path(body).unlink(missing_ok=True)


# --- agent runtime adapter ------------------------------------------------------------------------

def _last_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    found: dict[str, Any] | None = None
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _end = dec.raw_decode(text[i:])
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                found = obj
    if found is None:
        raise ValueError("agent command printed no JSON object")
    return found


def command_runner(command: str, *, timeout: float = 600) -> AgentRunner:
    """Agent-runtime adapter: run ``command`` (shell) once per check.

    The prompt goes to stdin; ``KHEPRI_EVAL_SCHEMA`` (JSON Schema of the answer) and
    ``KHEPRI_EVAL_LABEL`` are set in the environment. The command must print the JSON answer
    (the last JSON object on stdout is used).
    """
    def _run(prompt: str, schema: dict[str, Any], label: str) -> dict[str, Any]:
        env = {**os.environ, "KHEPRI_EVAL_SCHEMA": json.dumps(schema), "KHEPRI_EVAL_LABEL": label}
        res = subprocess.run(command, shell=True, input=prompt, capture_output=True, text=True,
                             env=env, timeout=timeout, check=True)
        return _last_json_object(res.stdout)
    return _run


# --- CLI ------------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="khepri eval-harness", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--base-ref", default="origin/main", help="Control ref (default: origin/main).")
    p.add_argument("--head-ref", default="HEAD", help="Treatment ref, e.g. origin/<pr-branch> (default: HEAD).")
    p.add_argument("--agent-cmd", default=os.environ.get("KHEPRI_EVAL_AGENT_CMD"),
                   help="Shell command that answers one check: prompt on stdin, JSON on stdout "
                        "(env KHEPRI_EVAL_SCHEMA, KHEPRI_EVAL_LABEL). Default: $KHEPRI_EVAL_AGENT_CMD.")
    p.add_argument("--only", nargs="*", help="Scenario IDs or roles to run (default: all).")
    p.add_argument("--max-workers", type=int, default=4)
    p.add_argument("--list", action="store_true", help="Print scenarios and bundle sizes; call no agent.")
    p.add_argument("--pr", type=int, help="PR number to comment on with --post.")
    p.add_argument("--post", action="store_true", help="Post the scorecard as a PR comment (needs --pr).")
    p.add_argument("--json-out", type=Path, help="Also write the full result JSON here.")
    p.add_argument("--fail-on-regression", action="store_true", help="Exit 1 when any scenario regresses.")
    p.add_argument("--no-fetch", action="store_true", help="Skip `git fetch origin`.")
    p.add_argument("--repo-root", type=Path, default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)
    repo = (ns.repo_root or Path.cwd()).resolve()
    cfg = load_config(repo)
    if ns.list:
        out = {
            "scenarios": [{"id": s["id"], "role": s["role"], "title": s["title"]} for s in scenarios(cfg)],
            "sizes": {ref: {r: len(load_bundle(repo, cfg, ref, r)) for r in EVAL_ROLES}
                      for ref in (ns.base_ref, ns.head_ref)},
        }
        print(json.dumps(out, indent=2))
        return 0
    if not ns.agent_cmd:
        print("ERROR: pass --agent-cmd (or set KHEPRI_EVAL_AGENT_CMD) to the command that runs one agent "
              "check; use --list to inspect scenarios without an agent.", file=sys.stderr)
        return 2
    if ns.post and ns.pr is None:
        print("ERROR: --post needs --pr", file=sys.stderr)
        return 2
    result = run_eval(repo, cfg, command_runner(ns.agent_cmd), base_ref=ns.base_ref, head_ref=ns.head_ref,
                      max_workers=ns.max_workers, fetch=not ns.no_fetch, only=ns.only)
    if ns.post:
        result["posted_url"] = post_pr_comment(repo, ns.pr, result["report"])
    if ns.json_out:
        ns.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(result["report"])
    print(json.dumps({k: result[k] for k in ("base_pass", "head_pass", "total", "regressions", "improvements")}))
    return 1 if ns.fail_on_regression and result["regressions"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
