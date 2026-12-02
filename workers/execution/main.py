"""Collect the fixed OpenSearch benchmark rankings."""

from pathlib import Path

from research.experiments.execution_smoke import main

if __name__ == "__main__":
    main(Path(__file__).with_name("public_inputs.json"))
