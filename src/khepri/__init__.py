"""khepri-kb: disease-agnostic agentic AI harness for biomedical knowledge graphs."""
from __future__ import annotations

__version__ = "0.1.2"

from khepri.config import KhepriConfig, load_config

__all__ = ["KhepriConfig", "load_config", "__version__"]
