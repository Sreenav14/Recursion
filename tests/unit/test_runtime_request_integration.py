"""Offline proofs for request-matched runtime admission and image-scoped worker routing."""

from contextlib import nullcontext
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from pydantic import ValidationError

from research.development import scoped_lab_execution as lab
from research.evaluation.python_contract_proposal import PythonEvaluationProposal
from research.experiments.research_environment import MIB, ResearchEnvironment, ResearchResourceBudget, WheelPin
from research.experiments.runtime_catalog import RuntimeDependency, RuntimeManifest
from research.kernel import Scope, fingerprint
from research.persistence.runtime_catalog import RuntimeCatalog


DRAFT = {"dataset":"approved-dev", "reference_baseline":"constant", "resource_profile":"cpu",
         "metric":"mae", "k":None, "minimum_improvement":0.1, "workload":"Small scoped development fixture"}


class RuntimeRequestCatalogTests(TestCase):
    def setUp(self):
        self.scope=Scope.parse(uuid4(),uuid4())
        self.ref="docker.io/library/python@sha256:"+"a"*64
        self.wheel=RuntimeDependency(name="alpha",version="1.0",filename="alpha-1.0-py3-none-any.whl",sha256="c"*64)
        self.manifest=RuntimeManifest(
            image_ref=self.ref,language="python",version="3.13.2",adapter="research-python-v2",
            platform="linux/amd64",abi="cp313",capabilities=("run","test"),
            dependency_roots=("alpha",),dependencies=(self.wheel,),
        )
        self.other=RuntimeManifest.model_validate(self.manifest.model_dump() | {"image_ref":self.ref[:-64]+"b"*64,
                                             "version":"3.12.2","abi":"cp312"})
        self.runtime=dict(language="python",version="3.13.2",platform="linux/amd64",abi="cp313",capabilities=["run"],
                          dependencies=[self.wheel.model_dump(mode="json")])

    def catalog(self, *manifests):
        def approved(_cursor,_scope,image_ref=None):
            return {manifest.digest:manifest for manifest in manifests
                    if image_ref is None or manifest.image_ref==image_ref}
        return patch.object(RuntimeCatalog,"approved",side_effect=approved)

    def test_db_json_request_keeps_exact_wheels_without_mutating_legacy_proposal(self):
        old=PythonEvaluationProposal.model_validate(DRAFT)
        self.assertIsNone(old.runtime_request)
        self.assertEqual(fingerprint(old.model_dump(mode="json")),fingerprint(DRAFT))
        proposal=PythonEvaluationProposal.model_validate(DRAFT | {"runtime_request":self.runtime})
        self.assertEqual(proposal.runtime_request.dependencies,(self.wheel,))
        self.assertNotEqual(fingerprint(proposal.model_dump(mode="json")),fingerprint(DRAFT))
        for bogus in (
            self.runtime | {"language":"node"},
            self.runtime | {"capabilities":["test"]},
            self.runtime | {"install":"https://example.test/package"},
            self.runtime | {"dependencies":[self.wheel.model_dump(mode="json") | {"requires":["missing"]}]},
        ):
            with self.subTest(bogus=bogus), self.assertRaises(ValidationError):
                PythonEvaluationProposal.model_validate(DRAFT | {"runtime_request":bogus})

    def test_scoped_request_selects_among_distinct_runtime_versions_but_not_wrong_hash_or_alias(self):
        request=PythonEvaluationProposal.model_validate(DRAFT | {"runtime_request":self.runtime}).runtime_request
        with self.catalog(self.manifest,self.other):
            self.assertEqual(RuntimeCatalog.select_python(None,self.scope,request),(self.manifest.digest,self.manifest))
            self.assertEqual(RuntimeCatalog.python_images(None,self.scope),(self.ref,self.other.image_ref))
        unsupported=RuntimeManifest.model_validate(self.manifest.model_dump() | {"adapter":"other-adapter"})
        with self.catalog(unsupported):
            self.assertIsNone(RuntimeCatalog.select_python(None,self.scope,request))
        with self.catalog(self.manifest.model_copy(update={"dependencies":(
                                  self.wheel.model_copy(update={"sha256":"d"*64}),)})):
            self.assertIsNone(RuntimeCatalog.select_python(None,self.scope,request))
        alias=self.manifest.model_copy(update={"image_ref":self.ref[:-64]+"e"*64})
        with self.catalog(self.manifest,alias):
            self.assertIsNone(RuntimeCatalog.select_python(None,self.scope,request))

    def test_approved_environment_matches_request_and_exact_lock(self):
        wheel=WheelPin(self.wheel.name,self.wheel.version,self.wheel.filename,self.wheel.sha256)
        budget=ResearchResourceBudget(1,256*MIB,128*MIB,40,4,2,128*MIB,64,32,64*1024,
            4096,4096,0,0,0,4096,100,250,65536)
        env=ResearchEnvironment(self.scope.workspace_id,self.scope.project_id,self.ref,budget,
                                wheel_roots=("alpha",),wheels=(wheel,))
        request=PythonEvaluationProposal.model_validate(DRAFT | {"runtime_request":self.runtime}).runtime_request
        with self.catalog(self.manifest,self.other):
            self.assertTrue(RuntimeCatalog.match_environment(None,self.scope,env,request=request))
            self.assertTrue(RuntimeCatalog.match_environment(None,self.scope,env))
            self.assertFalse(RuntimeCatalog.match_environment(None,Scope.parse(uuid4(),uuid4()),env,request=request))
        with self.catalog(self.other):
            self.assertFalse(RuntimeCatalog.match_environment(None,self.scope,env,request=request))
        with self.catalog(self.manifest,self.manifest.model_copy(update={"abi":"abi-other"})):
            self.assertFalse(RuntimeCatalog.match_environment(None,self.scope,env,request=request))


class RuntimeRoutingWorkerTests(IsolatedAsyncioTestCase):
    async def test_runner_filters_stages_by_image_and_never_uses_legacy_claim_if_filter_missing(self):
        workspace=uuid4()
        scope=Scope.parse(uuid4(),uuid4())
        refs=tuple("docker.io/library/python@sha256:"+v*64 for v in ("a","b"))
        ready=Mock()
        ready.supports_image_claim.return_value=True
        unready=Mock()
        unready.supports_image_claim.return_value=False
        checks=Mock(return_value=object())
        runtime=lab.RestrictedLabExecution(
            workspace_id=workspace,discover_connect=Mock(),execution_connect=Mock(),provider=Mock(),
            home="sandbox",runtime_idle=AsyncMock(),object_eligible=Mock(return_value=True),
            object_store_for_scope=Mock(return_value=Mock()),object_image_for_scope=Mock(
                side_effect=AssertionError("No fallback to global/single catalog")),
            object_images_for_scope=Mock(return_value=refs),object_approved_environment=Mock(),
            additional_python_scopes=Mock(return_value=(scope,)),workspace_checks_for_scope=checks,
        )
        with (
            patch.object(lab,"active_project_scopes",return_value=iter(())),
            patch.object(lab,"ObjectResultTransport",side_effect=(unready,ready)) as transport,
            patch("workers.execution.sandbox_fixtures.claim_native_slot",return_value=nullcontext()),
            patch("workers.execution.sandbox_fixtures.run_restricted_once",new_callable=AsyncMock) as dispatch,
        ):
            dispatch.return_value=False
            self.assertFalse(await runtime.poll())
        self.assertEqual([call.kwargs["expected_image_ref"] for call in transport.call_args_list],list(refs))
        self.assertTrue(all(call.kwargs["require_image_claim"] is True for call in transport.call_args_list))
        dispatch.assert_awaited_once()
        self.assertEqual(dispatch.await_args.kwargs["object_image_ref"],refs[1])
        self.assertTrue(dispatch.await_args.kwargs["object_only"])
        self.assertIs(dispatch.await_args.kwargs["workspace_checks"], checks.return_value)


class RuntimeRoutingEvaluatorTests(TestCase):
    def test_evaluator_publishes_each_exact_ready_digest_and_refuses_removed_images(self):
        workspace=uuid4()
        scope=Scope.parse(uuid4(),uuid4())
        refs=tuple("docker.io/library/python@sha256:"+v*64 for v in ("a","b"))
        scoped=Mock(side_effect=[refs,refs[1:]])
        prediction,cases=Mock(),Mock()
        prediction.service_ready.return_value=cases.service_ready.return_value=True
        role=lab.RestrictedLabEvaluation(
            workspace_id=workspace,discover_connect=Mock(),evaluation_connect=Mock(),image_digest=None,
            object_eligible=Mock(return_value=True),object_stores_for_scope=Mock(return_value=(prediction,cases)),
            object_image_for_scope=Mock(side_effect=AssertionError("No fallback to a singleton")),
            object_images_for_scope=scoped,object_approved_environment=Mock(),
            additional_python_scopes=Mock(return_value=(scope,)),
        )
        pairs=[Mock(),Mock()]
        for pair in pairs:
            pair.supports_image_claim.return_value=True
            pair.record_object_readiness.return_value=True
        with (
            patch.object(lab,"active_project_scopes",side_effect=lambda *_: iter(())),
            patch.object(lab,"ObjectResultTransport",side_effect=pairs) as transport,
            patch.object(lab,"work_object_evaluation",return_value=False) as score,
        ):
            self.assertFalse(role.poll())
            self.assertFalse(role.poll())
        self.assertEqual([call.kwargs["expected_image_ref"] for call in transport.call_args_list],list(refs))
        self.assertEqual([call.kwargs["python_image_digest"] for call in score.call_args_list],
                         ["sha256:"+"a"*64,"sha256:"+"b"*64,"sha256:"+"b"*64])
        self.assertEqual([call.kwargs["ready"] for call in pairs[0].record_object_readiness.call_args_list],[True,False])

