"""Independent benchmark evaluation."""

from importlib.util import find_spec
from pathlib import Path
import sys


def _ensure_synthetic_benchmarks_importable() -> None:
    """Expose checkout synthetic benchmarks in editable uv development installs."""
    if find_spec("recursion_benchmarks") is not None:
        return
    synthetic = Path(__file__).resolve().parents[3] / "benchmarks" / "synthetic"
    if (synthetic / "recursion_benchmarks").is_dir():
        text = str(synthetic)
        if text not in sys.path:
            sys.path.append(text)


_ensure_synthetic_benchmarks_importable()
