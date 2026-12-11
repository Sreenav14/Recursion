import json
from types import SimpleNamespace
import unittest
from uuid import uuid4

from research.evaluation.registered_decision_contract import (
    baseline_manifest, development_cohort, public_descriptor, require_registered_descriptor,
)
from research.orchestration.objective_research import (
    ObjectiveProposal, WorkspaceSpecialistResult, conduct_objective_study,
)


class RegisteredDecisionContractTests(unittest.TestCase):
    def test_pin_is_public_and_changes_are_rejected(self):
        public = public_descriptor()
        features, cases, labels = development_cohort()
        self.assertEqual(public["feature_names"], list(features))
        self.assertEqual(len(cases), len(labels))
        self.assertNotIn("rows", public)
        self.assertNotIn("labels", public)
        with self.assertRaises(ValueError):
            require_registered_descriptor(public | {"dataset_sha256": "0"*64})

    def test_study_retains_fixed_baseline_and_never_sends_labels_or_claims_a_score(self):
        sent = []
        def call(route, key, request):
            sent.append(json.loads(request.structured_input))
            if route == "plan":
                return ObjectiveProposal.model_validate(dict(title="Queue",interpretation="Compare policy",
                    questions=["What is suitable?"],success_criteria=["Same cases"],specialists=[
                    {"role":"Analyst","question":"Propose a bounded candidate","profile":"research"}]))
            return WorkspaceSpecialistResult.model_validate(dict(open_questions=[],approaches=[
                dict(title="Wait-aware policy", hypothesis="Wait may matter", proposed_test="Compare identical cases",
                    claims=[], workspace=dict(entrypoint="candidate.py", files=[
                        dict(path="candidate.py",kind="source",content="queue_length > 5 or wait_minutes >= 12")],
                    metric="accuracy",baseline="Registered policy",acceptance_criterion="Independent comparison",
                    representative_inputs="Bounded integers"))]))
        result=conduct_objective_study(plan_id=uuid4(),
            plan={"objective":"Audit a synthetic queue rule","generate_workspace":True,
                  "restricted_contract":public_descriptor()},
            runtime=SimpleNamespace(plan_route_id="plan",model_profiles={"research":"r"},
                                    specialist_route_by_logical_model={"r":"specialist"}),
            call=call,gather=lambda *_:[],alive=lambda:True,
            budget=SimpleNamespace(max_calls=4,max_iterations=0))
        self.assertEqual(result["execution_status"],"blocked")
        self.assertEqual(len(result["experimental_workspaces"]),2)
        self.assertEqual(result["experimental_workspaces"][0]["version_sha256"],baseline_manifest()["version_sha256"])
        self.assertTrue(all(x["registered_development_contract"]==public_descriptor() for x in sent))
        self.assertNotIn('"labels"',json.dumps(sent))
        self.assertNotIn('"rows"',json.dumps(sent))
