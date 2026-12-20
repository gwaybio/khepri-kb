"""Per-agent gitconfig renderer (souls and skills live in templates/harness.py)."""
from __future__ import annotations

from khepri.config import AgentRole, KhepriConfig


def render_agent_gitconfig(agent: AgentRole, cfg: KhepriConfig) -> str:
    return (
        "[user]\n"
        f"    name = {agent.git_name(cfg.project.slug)}\n"
        f"    email = {agent.git_email(cfg.project.bot_domain)}\n"
    )
