"""Ensure zero accidental NF1 or legacy named-agent leakage inside `src/khepri/`."""
from __future__ import annotations

import re
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "khepri"

FORBIDDEN_RE = re.compile(
    r"\b("
    r"nf1|nf-1|neurofibromin|neurofibromatosis|selumetinib|mirdametinib|"
    r"gregory|graude|dirk|otto|archie|rey|kim|stan|agnes|emily|milo|"
    r"nf1-swarm|NF1_ALLOW_MAIN_PUSH|NF1_BUILD_LIVE"
    r")\b",
    re.IGNORECASE,
)

TEXT_SUFFIXES = {".py", ".yaml", ".yml", ".json", ".md", ".sh", ".css", ".js", ".html", ".cypher", ".txt"}


def test_no_nf1_leakage_in_package_source() -> None:
    hits: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            m = FORBIDDEN_RE.search(line)
            if m:
                rel = path.relative_to(SRC_ROOT)
                hits.append(f"{rel}:{lineno}: matched {m.group(0)!r} -> {line.strip()[:100]}")
    assert not hits, "Found NF1 / legacy agent leakage in src/khepri/:\n" + "\n".join(hits)
