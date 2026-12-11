"""Exact reusable evaluator policy selection; no service credentials or objects."""

from dataclasses import asdict, replace
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from research.api.object_storage import ObjectRef
from research.development.reusable_python_policy import reusable_policies, resolve_python_execution_policy
from research.evaluation.python_contract_proposal import PythonEvaluationProposal
from research.experiments.research_environment import MIB,ObjectDatasetHandle,ResearchEnvironment,ResearchResourceBudget
from research.experiments.research_objects import dataset_object_key
from research.kernel import Scope


class ReusablePackageResolutionTests(TestCase):
    def setUp(self):
        self.scope=Scope.parse(uuid4(),uuid4())
        self.selection=dict(dataset="source",reference_baseline="approved-baseline",resource_profile="cpu",
                            metric="mae",k=None,minimum_improvement=0.2)
        data=ObjectDatasetHandle(self.scope.workspace_id,self.scope.project_id,uuid4(),uuid4(),
                                 "f"*64,"d"*64,192,"application/json","development_features")
        limits=ResearchResourceBudget(1,256*MIB,128*MIB,40,4,2,128*MIB,64,32,64*1024,
                                      4096,4096,0,0,0,4096,100,250,65536)
        self.env=ResearchEnvironment(self.scope.workspace_id,self.scope.project_id,
            "docker.io/library/python@sha256:"+"a"*64,limits,datasets=(data,))
        self.other=replace(self.env,image_ref=self.env.image_ref[:-64]+"b"*64)
        self.feature=asdict(ObjectRef("ar-sources",dataset_object_key(data),"valid-v1",data.content_sha256,data.byte_count))
        self.record=dict(workspace_id=str(self.scope.workspace_id),project_id=str(self.scope.project_id),
                         selection=self.selection,environment=self.env.provenance(),feature=self.feature,
                         baseline_profile=["independent-base",1,"e"*64],cohort_sha256="c"*64)

    def proposal(self, **changes):
        return PythonEvaluationProposal.model_validate(self.selection | {"workload":"Bounded workload"} | changes)

    def test_scope_and_exact_development_object_are_checked_before_runtime(self):
        for feature_changes in (
            {"key":self.feature["key"].replace(str(self.scope.project_id),str(uuid4()))},
            {"version_id":"NULL"}, {"sha256":"0"*64}, {"size_bytes":193}, {"bucket":"ar-benchmarks"},
        ):
            with self.subTest(feature_changes=feature_changes), self.assertRaises((ValueError,PermissionError)):
                reusable_policies(json.dumps([self.record | {"feature":self.feature | feature_changes}]))
        entries=reusable_policies(json.dumps([self.record]))
        with patch("research.development.reusable_python_policy.RuntimeCatalog.match_environment") as runtime:
            self.assertEqual(resolve_python_execution_policy(None,Scope.parse(uuid4(),uuid4()),self.proposal(),entries),
                             (None,"object_review_policy_missing"))
            self.assertEqual(resolve_python_execution_policy(None,self.scope,self.proposal(metric="rmse"),entries),
                             (None,"object_review_policy_missing"))
            runtime.assert_not_called()

    def test_same_selector_across_distinct_images_requires_unique_approved_runtime(self):
        other=self.record | {"environment":self.other.provenance()}
        with self.assertRaisesRegex(ValueError,"same exact image"):
            reusable_policies(json.dumps([self.record,self.record]))
        entries=reusable_policies(json.dumps([self.record,other]))
        with patch("research.development.reusable_python_policy.RuntimeCatalog.match_environment") as runtime:
            runtime.return_value=True
            self.assertEqual(resolve_python_execution_policy(None,self.scope,self.proposal(),entries),
                             (None,"object_review_pins_invalid"))
            proposal=self.proposal(runtime_request=dict(language="python",version="3.13.2",platform="linux/amd64",
                                                        abi="cp313",capabilities=["run"]))
            runtime.side_effect=lambda c,s,env,*,request: env==self.other and request is proposal.runtime_request
            chosen, blocker=resolve_python_execution_policy(None,self.scope,proposal,entries)
            self.assertIsNone(blocker)
            self.assertEqual(chosen.environment,self.other)
            self.assertEqual(chosen.baseline_profile,("independent-base",1,"e"*64))

