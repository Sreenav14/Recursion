import json

import unittest

from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.numeric_model_revision import advise_numeric_revision


def inputs(**overrides):
    return dict(thread_id="scope", comparison_id="verified-development",
                experiment_summary="Frozen regression development benchmark.",
                metrics={"baseline_mae": 1.0, "candidate_mae": 1.2, "samples": 10},
                knobs={"regularizer": [0.1, 0.2], "iterations": [2, 3]},
                current={"regularizer": 0.1, "iterations": 2},
                remaining_trials=1, route="approved", alive=lambda: True) | overrides


class NumericModelRevisionTests(unittest.TestCase):
    def test_revision_is_checkpointed_and_only_sees_aggregate_feedback(self):
        requests = []

        def call(route, operation, request):
            requests.append((route, operation, json.loads(request.structured_input)))
            return {"action": "revise", "rationale": "Check a stronger regularizer.",
                    "changes": {"regularizer": 0.2}}

        store = new_checkpointer()
        first = advise_numeric_revision(store, **inputs(call=call))
        assert first.changes == {"regularizer": 0.2}
        assert advise_numeric_revision(store, **inputs(call=call)) == first
        assert len(requests) == 1
        assert requests[0][2]["development_aggregates"]["samples"] == 10
        assert "comparison_id" not in requests[0][2]
        with self.assertRaisesRegex(ValueError, "checkpoint inputs changed"):
            advise_numeric_revision(store, **inputs(call=call, metrics={"samples": 11}))


    def test_revision_refuses_unknown_out_of_range_duplicate_or_multiple_changes(self):
        for changes in ({"wrong": 1}, {"iterations": 2}, {"iterations": 3.0},
                        {"regularizer": 0.4}, {"iterations": 3, "regularizer": 0.2}):
            with self.subTest(changes=changes):
                def call(*args):
                    return {"action": "revise", "rationale": "Test an invalid change.", "changes": changes}
                with self.assertRaises(ValueError):
                    advise_numeric_revision(new_checkpointer(), **inputs(call=call))


    def test_no_remaining_trial_never_calls_model(self):
        def call(*args):
            self.fail("budget exhausted")
        assert advise_numeric_revision(new_checkpointer(), **inputs(call=call, remaining_trials=0)) is None
