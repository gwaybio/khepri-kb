"""Template package for Khepri-KB repository scaffolding."""
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent / "static"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

__all__ = ["ASSETS_DIR", "STATIC_DIR"]
