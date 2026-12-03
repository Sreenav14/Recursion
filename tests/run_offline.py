"""Run the deterministic Python suites without live acceptance harnesses."""

from pathlib import Path
import unittest


def test_ids(group):
    for case in group:
        if isinstance(case, unittest.TestSuite):
            yield from test_ids(case)
        else:
            yield case.id()


def main():
    tests = Path(__file__).resolve().parent
    suite = unittest.TestSuite(unittest.TestLoader().discover(str(directory)) for directory in (
        tests, tests / "agent_evals", tests / "integration",
    ))
    ids = tuple(test_ids(suite))
    if len(ids) != len(set(ids)):
        raise SystemExit("Offline discovery collected duplicate test IDs.")
    print(f"Collected {len(ids)} distinct offline tests.", flush=True)
    return not unittest.TextTestRunner().run(suite).wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(main())
