from dataclasses import asdict
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import Mock, call
from uuid import uuid4

from research.api.object_storage import ObjectRef
from research.evaluation.object_research_worker import work_object_evaluation
from . import test_object_research_metrics as metrics_fixture


class ObjectResearchWorkerTest(TestCase):
    def setUp(self):
        self.fixture=metrics_fixture.ObjectMetricsTests()
        self.fixture.setUp()
        f=self.fixture
        payload=json.dumps(f.cases,ensure_ascii=True,separators=(",",":")).encode()
        ref=ObjectRef("ar-benchmarks","private/versioned/test",str(uuid4()),sha256(payload).hexdigest(),len(payload))
        self.case_store=metrics_fixture.FakeVersionedStore()
        self.case_store.versions[ref]=(payload,)
        self.job=uuid4()
        self.claim={"execution_profile":"research-python-v2","image_digest":f.env.image_digest,
            "environment":f.env.provenance(),"environment_sha256":f.env.environment_sha256,
            "metric":f.spec.metric,"k":f.spec.k,"development_split_id":str(f.split),
            "input_sha256":f.approval.input_sha256,"protected_cohort_sha256":f.approval.protected_cohort_sha256,
            "runtime_version":f.approval.runtime_version,"baseline_version":f.approval.baseline_version,
            "candidate_version":f.approval.candidate_version,"baseline_receipt_sha256":f.base.receipt_sha256,
            "candidate_receipt_sha256":f.cand.receipt_sha256,"ranking_output_limit":f.approval.ranking_output_limit,
            "case_object":asdict(ref),"case_count":2,"id":str(self.job),"fence":1,
            "pair":{name:asdict(lane)|{"attempt_id":str(lane.attempt_id)}
                    for name,lane in (("baseline",f.base),("candidate",f.cand))}}
        self.transport=Mock()
        self.transport.claim_evaluation.return_value=self.claim
        self.transport.evaluation_active.return_value=True

    def score(self):
        return work_object_evaluation(self.transport,scope=self.fixture.scope,worker_id="eval-one",
            case_store=self.case_store,prediction_store=self.fixture.store,python_image_digest=self.fixture.env.image_digest)

    def test_only_selected_versions_aggregate_and_fenced_finish(self):
        self.assertTrue(self.score())
        self.assertEqual(len(self.case_store.calls),1)
        self.assertEqual(len(self.fixture.store.calls),2)
        self.assertEqual(self.transport.evaluation_active.call_args_list,[call(self.job,"eval-one",1)]*2)
        result=self.transport.finish_evaluation.call_args.kwargs["scores"]
        self.assertEqual((result.samples,result.improvement),(2,.5))

    def test_fence_lost_during_scoring_does_not_publish(self):
        self.transport.evaluation_active.side_effect=[True,False]
        self.assertTrue(self.score())
        self.transport.finish_evaluation.assert_not_called()

    def test_mismatched_count_does_not_read_predictions(self):
        self.claim["case_count"]=3
        self.assertTrue(self.score())
        self.assertEqual(self.fixture.store.calls,[])
        self.transport.finish_evaluation.assert_called_once_with(
            self.job,"eval-one",1,error="restricted_evaluation_rejected_inputs")



class ObjectExecutionDiagnosticsTest(TestCase):
    def test_failed_lane_logs_only_fixed_phase_and_preserves_fenced_cleanup(self):
        import asyncio
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from research.experiments.restricted_candidate import RestrictedCandidateApproval
        from workers.execution.object_research import work_object_execution

        fixture = metrics_fixture.ObjectMetricsTests()
        fixture.setUp()
        for failing_lane, phase in (("baseline", "guest_lifecycle"), ("candidate", "receipt_pin")):
            with self.subTest(lane=failing_lane):
                plan, comparison, job = uuid4(), uuid4(), uuid4()
                approval = RestrictedCandidateApproval(
                    fixture.scope, plan, comparison, "a" * 64, "b" * 64, (), "c" * 64,
                    "native", fixture.env.image_digest, "research-python-v2",
                )
                claim = {"execution_profile": approval.execution_profile, "id": str(job), "fence": 7,
                         "deadline": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
                         "plan_id": str(plan), "comparison_id": str(comparison),
                         "environment": fixture.env.provenance(),
                         "environment_sha256": fixture.env.environment_sha256,
                         "feature_object": asdict(fixture.base.predictions),
                         "runtime_version": approval.runtime_version, "image_digest": approval.image_digest,
                         "input_sha256": approval.input_sha256}
                for lane in ("baseline", "candidate"):
                    claim[lane] = {}
                    claim[lane + "_version"] = getattr(approval, lane + "_version")
                    claim[lane + "_attempt_id"] = str(approval.attempt_id(lane))
                    claim[lane + "_profile"] = (lane, 1, "d" * 64)
                transport = Mock(scope=fixture.scope)
                provider = Mock(destroy=AsyncMock())
                transport.handoff_results.return_value = True
                run = AsyncMock(side_effect=(
                    ValueError("private dataset path and guest output") if failing_lane == "baseline" else
                    [SimpleNamespace(input_sha256=approval.input_sha256), SimpleNamespace(input_sha256="wrong")]
                ))
                with patch("workers.execution.object_research.run_object_research", run), self.assertLogs(
                    "workers.execution.object_research", level="WARNING"
                ) as logs:
                    self.assertTrue(asyncio.run(work_object_execution(
                        transport, provider, Mock(), owner="worker", claim=claim, host_ready=lambda _: True,
                    )))
                self.assertEqual(logs.output, [
                    "WARNING:workers.execution.object_research:Object comparison lane failed: "
                    f"job={job} fence=7 lane={failing_lane} phase={phase}"
                ])
                provider.destroy.assert_has_awaits([call(approval.attempt_id("baseline")),
                                                   call(approval.attempt_id("candidate"))])
                transport.handoff_results.assert_called_once_with(
                    job, "worker", 7, results=None, error="comparison_rejected",
                )

class ObjectExecutionRecoveryTest(TestCase):
    def setUp(self):
        from datetime import datetime, timedelta, timezone
        from unittest.mock import AsyncMock

        from research.experiments.restricted_candidate import RestrictedCandidateApproval

        fixture = metrics_fixture.ObjectMetricsTests()
        fixture.setUp()
        self.scope = fixture.scope
        self.job = uuid4()
        self.approval = approval = RestrictedCandidateApproval(
            self.scope, uuid4(), uuid4(), "a" * 64, "b" * 64, (), "c" * 64,
            "native", fixture.env.image_digest, "research-python-v2",
        )
        self.claim = {
            "execution_profile": approval.execution_profile, "id": str(self.job), "fence": 7,
            "deadline": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
            "plan_id": str(approval.plan_id), "comparison_id": str(approval.evaluation_id),
            "environment": fixture.env.provenance(), "environment_sha256": fixture.env.environment_sha256,
            "feature_object": asdict(fixture.base.predictions), "runtime_version": approval.runtime_version,
            "image_digest": approval.image_digest, "input_sha256": approval.input_sha256,
        }
        for lane in ("baseline", "candidate"):
            self.claim[lane] = {}
            self.claim[f"{lane}_version"] = getattr(approval, f"{lane}_version")
            self.claim[f"{lane}_attempt_id"] = str(approval.attempt_id(lane))
            self.claim[f"{lane}_profile"] = (lane, 1, "d" * 64)
        self.transport = Mock(scope=self.scope)
        self.provider = Mock(destroy=AsyncMock())
        self.transport.handoff_results.return_value = True
        self.store = Mock()
        self.ready = Mock(return_value=True)

    def run_claim(self):
        import asyncio
        from workers.execution.object_research import work_object_execution

        return asyncio.run(work_object_execution(
            self.transport, self.provider, self.store, owner="worker", claim=self.claim, host_ready=self.ready,
        ))

    def test_cancelled_before_dispatch_does_not_run_or_retain_objects(self):
        from unittest.mock import patch

        self.transport.execution_active.return_value = False
        with patch("workers.execution.object_research.run_object_research") as run:
            self.assertTrue(self.run_claim())
        self.transport.execution_active.assert_called_once_with(self.job, "worker", 7)
        run.assert_not_called()
        self.assertEqual(self.store.mock_calls, [])
        self.provider.destroy.assert_has_awaits([
            call(self.approval.attempt_id("baseline")), call(self.approval.attempt_id("candidate")),
        ])
        self.transport.handoff_results.assert_called_once_with(
            self.job, "worker", 7, results=None, error="worker_interrupted",
        )

    def test_failed_recovery_cleanup_keeps_job_then_new_fence_reconciles_without_rerun(self):
        from unittest.mock import patch

        from research.experiments.restricted_worker import RestrictedCleanupIncomplete

        self.claim.update(recovering=True, fence=8)
        self.provider.destroy.side_effect = [RuntimeError("transient"), None, None, None]
        with patch("workers.execution.object_research.run_object_research") as run:
            with self.assertLogs("research.experiments.restricted_worker", level="ERROR"):
                with self.assertRaises(RestrictedCleanupIncomplete):
                    self.run_claim()
            self.transport.handoff_results.assert_not_called()
            self.claim["fence"] = 9
            self.assertTrue(self.run_claim())
        run.assert_not_called()
        self.assertEqual(self.store.mock_calls, [])
        self.transport.execution_active.assert_not_called()
        self.provider.destroy.assert_has_awaits([
            call(self.approval.attempt_id("baseline")), call(self.approval.attempt_id("candidate")),
        ] * 2)
        self.transport.handoff_results.assert_called_once_with(
            self.job, "worker", 9, results=None, error="worker_interrupted",
        )

