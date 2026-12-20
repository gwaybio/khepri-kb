"""Offline tests for the generated claim-pipeline runtime adapter and the A/B harness eval.

The generated `scripts/workflows/claim_pipeline.py` is executed with fake runtime globals
(`args`, `agent`, `parallel`, `finish`, `log`) and a fake `subprocess.run` standing in for
`git` and `khepri queue`, so no agent, network or GitHub call is made.
"""
from __future__ import annotations

import ast
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from khepri.cli import main as khepri_main
from khepri.config import load_config
from khepri.core import eval_harness as ev
from khepri.templates.scripts import render_claim_pipeline_workflow, render_eval_harness_workflow


def _init(target: Path) -> Path:
    assert khepri_main([
        "init", str(target), "--slug", "tsc-kb", "--disease", "Tuberous Sclerosis Complex",
        "--short-name", "TSC", "--repo", "example-org/tsc-kb", "--pi-name", "Jane Doe",
        "--pi-email", "jane@example.org", "--pi-github", "janedoe",
    ]) == 0
    return target


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _init(tmp_path_factory.mktemp("pipe") / "repo")


# --- claim pipeline adapter -----------------------------------------------------------------------

class FakeQueue:
    """Stands in for `subprocess.run` (git + `uv run khepri queue ...`)."""

    def __init__(self, ready: list[dict], queue_cited_failures: int = 0) -> None:
        self.ready = ready
        self.failures_left = queue_cited_failures
        self.calls: list[list[str]] = []
        self.lock = threading.Lock()

    def __call__(self, cmd, *a, **kw):
        cmd = [str(c) for c in cmd]
        with self.lock:
            self.calls.append(cmd)
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, "abc1234\n", "")
        assert cmd[:4] == ["uv", "run", "khepri", "queue"], cmd
        sub = cmd[6]
        if sub == "list-ready":
            limit = int(cmd[cmd.index("--limit") + 1])
            out: Any = self.ready[:limit]
        elif sub == "queue-cited":
            with self.lock:
                if self.failures_left > 0:
                    self.failures_left -= 1
                    raise subprocess.CalledProcessError(1, cmd, "", "secondary rate limit")
            pmids = cmd[cmd.index("--pmids") + 1:]
            pmids = [p for p in pmids if not p.startswith("--")]
            out = {"created": [{"pmid": p} for p in pmids], "duplicates": []}
        elif sub == "push-worktree":
            out = {"pushed": True}
        elif sub == "log-run":
            out = {"pushed_sha": "def5678"}
        else:
            raise AssertionError(f"unexpected queue command {cmd}")
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")

    def sub(self, name: str) -> list[list[str]]:
        return [c for c in self.calls if len(c) > 6 and c[6] == name]


def _ready(n: int) -> list[dict]:
    return [{"issue_number": 100 + i, "pmid": str(30000000 + i), "title": f"Paper {i}", "paper_type": "primary"}
            for i in range(n)]


def _fake_agent(cfg, prompts: list[tuple[str, str]], verifier_split: dict | None = None, explode: set | None = None):
    names = {r: cfg.agent(r).name for r in ("extractor", "grounder", "verifier", "curator")}
    lock = threading.Lock()

    def agent(role: str, prompt: str, output_schema: dict) -> dict:
        with lock:
            prompts.append((role, prompt))
        issue = int(role.split("#")[1].rstrip(")"))
        if explode and issue in explode:
            raise RuntimeError("worker crashed")
        ids = [f"pending_{issue}a", f"pending_{issue}b"]
        if role.startswith(names["extractor"]):
            return {"status": "extracted", "pmid": "1", "pending_ids": ids, "worktree": f"/wt/ext{issue}",
                    "cited_primary_pmids": [f"4{issue}"]}
        if role.startswith(names["grounder"]):
            return {"status": "grounded", "grounded_ids": ids, "worktree": f"/wt/gnd{issue}"}
        if role.startswith(names["verifier"]):
            if verifier_split:
                return verifier_split
            return {"status": "verified", "supported_ids": ids, "contradicted_ids": [], "unresolved_ids": []}
        if role.startswith(names["curator"]):
            return {"status": "curated", "accepted_ids": ids, "rejected_ids": [], "worktree": f"/wt/cur{issue}"}
        raise AssertionError(role)

    return agent


def _threaded_parallel(fns, max_concurrency=1):
    with ThreadPoolExecutor(max_workers=max_concurrency) as pool:
        return list(pool.map(lambda f: f(), fns))


def _run_pipeline(repo: Path, monkeypatch: pytest.MonkeyPatch, args: dict, fake: FakeQueue, agent) -> dict:
    source = render_claim_pipeline_workflow(load_config(repo))
    monkeypatch.chdir(repo)
    monkeypatch.setattr(subprocess, "run", fake)
    finished: list[dict] = []
    ns = {"__name__": "claim_pipeline", "args": args, "agent": agent, "parallel": _threaded_parallel,
          "finish": finished.append, "log": lambda msg: None}
    exec(compile(source, "claim_pipeline.py", "exec"), ns)
    assert len(finished) == 1
    return finished[0]


def test_generated_pipeline_is_valid_python_with_adapter_header(repo: Path) -> None:
    src = render_claim_pipeline_workflow(load_config(repo))
    ast.parse(src)
    first = src.splitlines()[0]
    assert first.startswith("# Optional adapter") and "run_workflow/message-agent API" in first
    assert '"""' not in src and "call_tool" not in src
    # Generated file on disk matches the renderer.
    assert (repo / "scripts" / "workflows" / "claim_pipeline.py").read_text() == src


def test_sliding_pool_processes_each_issue_once_up_to_max_papers(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config(repo)
    fake = FakeQueue(_ready(6))
    prompts: list[tuple[str, str]] = []
    summary = _run_pipeline(repo, monkeypatch, {"max_papers": 4, "concurrency": 2}, fake, _fake_agent(cfg, prompts))
    attempted = [r["issue_number"] for r in summary["results"]]
    assert sorted(attempted) == [100, 101, 102, 103]
    assert summary["papers_attempted"] == 4
    assert summary["completed_through_curator"] == 4
    assert summary["run_log"] == {"pushed_sha": "def5678"}
    assert len(summary["accepted_ids"]) == 8
    # Refill asks list-ready for more than the slot count, OA-only by default (khepri.yaml oa_only).
    assert all("--include-non-oa" not in c for c in fake.sub("list-ready"))
    # extractor, grounder and curator worktrees pushed through the serialized helper; extractor records the paper.
    pushes = fake.sub("push-worktree")
    assert len(pushes) == 12
    assert sum("--record-pmid" in c for c in pushes) == 4


def test_refill_runs_when_the_queue_drains(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config(repo)
    fake = FakeQueue(_ready(25))
    summary = _run_pipeline(repo, monkeypatch, {"max_papers": 25, "concurrency": 3}, fake, _fake_agent(cfg, []))
    assert sorted(r["issue_number"] for r in summary["results"]) == list(range(100, 125))
    assert len(fake.sub("list-ready")) >= 2  # first batch is capped at max(2*concurrency, 20)


def test_cited_primaries_are_queued_paywalled_too_and_transient_errors_do_not_abort(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load_config(repo)
    fake = FakeQueue(_ready(3), queue_cited_failures=1)
    summary = _run_pipeline(repo, monkeypatch, {"max_papers": 3, "concurrency": 1}, fake, _fake_agent(cfg, []))
    qc = fake.sub("queue-cited")
    assert len(qc) == 3
    assert all("--oa-only" not in c for c in qc)  # paywalled cited primaries get issues by default
    assert summary["papers_attempted"] == 3 and summary["completed_through_curator"] == 3
    assert summary["new_issues_queued"] == 2  # one transient failure, logged and skipped

    fake2 = FakeQueue(_ready(1))
    _run_pipeline(repo, monkeypatch, {"max_papers": 1, "queue_oa_only": True}, fake2, _fake_agent(cfg, []))
    assert all("--oa-only" in c for c in fake2.sub("queue-cited"))


def test_verifier_routes_per_claim_and_curator_skips_pytest(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config(repo)
    split = {"status": "mixed", "supported_ids": ["pending_100a"], "contradicted_ids": ["pending_100b"],
             "unresolved_ids": []}
    prompts: list[tuple[str, str]] = []
    summary = _run_pipeline(repo, monkeypatch, {"max_papers": 1, "include_verifier": True}, FakeQueue(_ready(1)),
                            _fake_agent(cfg, prompts, verifier_split=split))
    r = summary["results"][0]
    assert r["final_status"] == "partial_curated_with_held"
    assert r["held_claim_ids"] == ["pending_100b"]
    cur_prompt = next(p for role, p in prompts if role.startswith(cfg.agent("curator").name))
    assert "['pending_100a']" in cur_prompt and "HOLD" in cur_prompt and "pending_100b" in cur_prompt
    assert "Do NOT run `pytest`" in cur_prompt
    assert summary["held_or_blocked"][0]["held_claim_ids"] == ["pending_100b"]


def test_one_failing_paper_does_not_stop_the_run(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config(repo)
    summary = _run_pipeline(repo, monkeypatch, {"max_papers": 3, "concurrency": 2}, FakeQueue(_ready(3)),
                            _fake_agent(cfg, [], explode={101}))
    status = {r["issue_number"]: r["final_status"] for r in summary["results"]}
    assert status == {100: "completed_through_curator", 101: "error:RuntimeError", 102: "completed_through_curator"}


def test_dry_run_lists_queue_without_agents_or_run_log(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_agent(**kw):
        raise AssertionError("dry run must not dispatch agents")

    fake = FakeQueue(_ready(5))
    summary = _run_pipeline(repo, monkeypatch, {"max_papers": 3, "dry_run": True, "oa_only": False,
                                                "primary_only": True, "issues": [101, 102]}, fake, no_agent)
    assert [r["final_status"] for r in summary["results"]] == ["dry_run"] * 3
    lr = fake.sub("list-ready")[0]
    assert "--include-non-oa" in lr and "--primary-only" in lr and lr[-2:] == ["101", "102"]
    assert not fake.sub("log-run")


# --- A/B harness eval -----------------------------------------------------------------------------

def test_scenarios_are_generic_and_well_formed(repo: Path) -> None:
    cfg = load_config(repo)
    scs = ev.scenarios(cfg)
    assert len(scs) == 12 and len({s["id"] for s in scs}) == 12
    assert {s["role"] for s in scs} == set(ev.EVAL_ROLES)
    for s in scs:
        assert set(s["expect"]) <= set(s["schema"]["properties"]) == set(s["schema"]["required"])
        assert "@" not in s["prompt"]


def test_grade_is_deterministic_and_strict() -> None:
    expect = {"n": 2, "s": {"max": 3}, "b": True, "f": {"contains": "pending"}}
    assert ev.grade(expect, {"n": 2, "s": 3, "b": True, "f": "claims/pending/"})
    assert not ev.grade(expect, {"n": 2, "s": 4, "b": True, "f": "claims/pending/"})
    assert not ev.grade(expect, {"n": 2, "s": 3, "b": 1, "f": "claims/pending/"})  # 1 is not True
    assert not ev.grade(expect, {"n": 2, "s": True, "b": True, "f": "claims/pending/"})
    assert not ev.grade(expect, {"n": 2, "s": 3, "b": True})
    assert not ev.grade(expect, None)


def _git(repo: Path, *a: str) -> None:
    subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)


@pytest.fixture()
def git_repo(tmp_path: Path) -> Path:
    root = _init(tmp_path / "evalrepo")
    if not (root / ".git").exists():
        _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "base", "--no-verify")
    _git(root, "tag", "base")
    cfg = load_config(root)
    skill = root / ev.bundle_paths(cfg, "curator")[2]
    skill.write_text(skill.read_text() + "\nTREATMENT-MARKER: run pytest on every commit.\n")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qam", "head", "--no-verify")
    return root


def _oracle(cfg) -> ev.AgentRunner:
    """Answers every scenario correctly, except the curator pytest check on the treatment arm."""
    answers = {}
    for s in ev.scenarios(cfg):
        a = {}
        for k, v in s["expect"].items():
            a[k] = v["max"] if isinstance(v, dict) and "max" in v else (
                f"claims/{v['contains']}/" if isinstance(v, dict) else v)
        answers[s["id"]] = a

    def run(prompt: str, schema: dict, label: str) -> dict:
        sid = label.split(":", 1)[1]
        out = dict(answers[sid])
        if sid == "curator_validation_and_pr_boundary" and "TREATMENT-MARKER" in prompt:
            out["run_pytest_for_claim_only_commit"] = True
        if sid == "orchestrator_question_not_dispatch" and label.startswith("Eval base"):
            raise TimeoutError("agent call timed out")
        return out

    return run


def test_run_eval_reports_regressions_improvements_and_bundle_sizes(git_repo: Path) -> None:
    cfg = load_config(git_repo)
    res = ev.run_eval(git_repo, cfg, _oracle(cfg), base_ref="base", head_ref="HEAD", fetch=False, max_workers=3)
    assert res["total"] == 12
    assert res["regressions"] == ["curator_validation_and_pr_boundary"]
    assert res["improvements"] == ["orchestrator_question_not_dispatch"]  # base call errored
    assert res["base_pass"] == 11 and res["head_pass"] == 11
    assert res["results"]["orchestrator_question_not_dispatch"]["base"]["error"].startswith("TimeoutError")
    assert res["sizes"]["head"]["curator"] > res["sizes"]["base"]["curator"] > 0
    assert res["sizes"]["head"]["extractor"] == res["sizes"]["base"]["extractor"]
    report = res["report"]
    assert report.startswith(f"[{cfg.agent('orchestrator').name}] STATUS:")
    assert "| `curator_validation_and_pr_boundary`" in report and "REGRESSION" in report
    assert "@" not in report


def test_bundle_reads_each_ref_in_isolation(git_repo: Path) -> None:
    cfg = load_config(git_repo)
    assert "TREATMENT-MARKER" not in ev.load_bundle(git_repo, cfg, "base", "curator")
    head = ev.load_bundle(git_repo, cfg, "HEAD", "curator")
    assert "TREATMENT-MARKER" in head and "curation-checklist.md" in head
    assert ev.git_show(git_repo, "base", "does/not/exist.md") == ""


def test_command_runner_passes_prompt_and_schema(tmp_path: Path) -> None:
    script = tmp_path / "agent.py"
    script.write_text(
        "import json, os, sys\n"
        "prompt = sys.stdin.read()\n"
        "schema = json.loads(os.environ['KHEPRI_EVAL_SCHEMA'])\n"
        "print('thinking...')\n"
        "print(json.dumps({'label': os.environ['KHEPRI_EVAL_LABEL'], 'keys': schema['required'], 'n': len(prompt)}))\n"
    )
    import sys
    run = ev.command_runner(f"{sys.executable} {script}")
    out = run("hello", {"required": ["a"]}, "Eval base:x")
    assert out == {"label": "Eval base:x", "keys": ["a"], "n": 5}


def test_eval_cli_list_and_missing_agent(git_repo: Path, capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KHEPRI_EVAL_AGENT_CMD", raising=False)
    assert ev.main(["--repo-root", str(git_repo), "--list", "--base-ref", "base"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed["scenarios"]) == 12 and listed["sizes"]["base"]["curator"] > 0
    assert ev.main(["--repo-root", str(git_repo), "--no-fetch"]) == 2
    assert ev.main(["--repo-root", str(git_repo), "--agent-cmd", "true", "--post"]) == 2


def test_eval_workflow_adapter_uses_runtime_agent(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = render_eval_harness_workflow(load_config(repo))
    first = src.splitlines()[0]
    assert first.startswith("# Optional adapter") and "run_workflow/message-agent API" in first
    captured: dict = {}

    def fake_run_eval(repo_, cfg, runner, **kw):
        captured["answer"] = runner("p", {"type": "object"}, "Eval base:x")
        captured["mapped"] = kw["map_fn"](lambda x: x * 2, [1, 2])
        return {"report": "ok"}

    monkeypatch.setattr(ev, "run_eval", fake_run_eval)
    monkeypatch.chdir(repo)
    finished: list = []
    ns = {"__name__": "eval_harness", "args": {"base_ref": "base"},
          "agent": lambda role, prompt, output_schema: {"role": role},
          "parallel": _threaded_parallel, "finish": finished.append, "log": lambda m: None}
    exec(compile(src, "eval_harness.py", "exec"), ns)
    assert captured == {"answer": {"role": "Eval base:x"}, "mapped": [2, 4]}
    assert finished == [{"report": "ok"}]
