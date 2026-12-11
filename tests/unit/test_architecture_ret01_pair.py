from hashlib import sha256
import json
from unittest import TestCase
from uuid import uuid4
from pathlib import Path

from benchmarks.intelligence_v1.freeze import canonical, retrieval
from research.api.object_storage import ObjectRef
from research.evaluation import architecture_ret01_readiness as ret
from research.experiments import architecture_ret01_pair_guest as driver
from research.experiments.architecture_ret01_pair_execution import pair_score_ir
from research.kernel import Scope, fingerprint


class PairPilotTests(TestCase):
    def test_strict_bounded_feature_boundary(self):
        for expression in ("doc_id", "len(overlap)", "query[0]", "overlap ** 2", "x = 1", "True", "1.5"):
            with self.subTest(expression=expression), self.assertRaises((ValueError, SyntaxError)):
                pair_score_ir(expression)
        self.assertEqual(pair_score_ir("4*overlap + (3 if exact_phrase > 0 else 0)"),
                         ["+", ["*", 4, "overlap"], ["?", [">", "exact_phrase", 0], 3, 0]])
        features = driver._features("a b c", "a b d")
        self.assertEqual((features["overlap"], features["bigram_overlap"]), (2, 1))

    def test_baseline_parity_with_independent_counts_and_forged_artifact_rejection(self):
        public, private = next(retrieval())
        public_bytes, case_bytes = canonical(public), canonical(private)
        scope = Scope.parse(uuid4(), uuid4())
        attempt = uuid4()
        prefix = f"architecture-pilot/{scope.workspace_id}/{scope.project_id}/RET-01"

        class Store:
            def __init__(self, content):
                self.content = content
            def copy_verified(self, _, sink, *, max_bytes):
                if len(self.content) > max_bytes:
                    raise ValueError("Exceeded fixture ceiling")
                sink.write(self.content)

        pub = ObjectRef("ar-sources", f"{prefix}/public/{ret.PUBLIC}", "public", ret.PUBLIC, len(public_bytes))
        case = ObjectRef("ar-benchmarks", f"{prefix}/evaluator/{ret.CASES}", "case", ret.CASES, len(case_bytes))
        args = dict(scope=scope, public_ref=pub, public_store=Store(public_bytes), case_store=Store(case_bytes))
        features, pin = ret.project_ret01_runner_features(**args, case_ref=case)
        pair_report = driver.run(pair_score_ir("overlap"), json.loads(features))
        self.assertEqual(set(pair_report["scoring_calls"].values()), {18})
        with self.assertRaises(ValueError):
            ret.decode_pair_report(canonical(pair_report | {"scoring_calls": {qid: 109 for qid in ret.QUERY_IDS}}))
        packet = canonical(pair_report)
        result_hash = sha256(packet).hexdigest()
        pred = ObjectRef("ar-artifacts",
                         f"research-results/{scope.workspace_id}/{scope.project_id}/{attempt}/predictions/{result_hash}",
                         "prediction", result_hash, len(packet))
        receipt = {"schema":"ret01-pair-native-v1","task":"RET-01","cleanup_verified":True,
                   "attempt_id":str(attempt),"workspace_id":str(scope.workspace_id),"project_id":str(scope.project_id),
                   "public_sha256":ret.PUBLIC,"projected_features_sha256":pin,"predictions_sha256":result_hash,
                   "driver_sha256":sha256(Path(driver.__file__).read_text(encoding="utf-8").encode()).hexdigest(),
                   "candidate_version_sha256":"4"*64,"workspace_version_sha256":"5"*64,"candidate_source_sha256":"6"*64,
                   "command_wall_ns":1, "scoring_calls":pair_report["scoring_calls"]}
        call = args | dict(attempt_id=attempt, evaluator_ref=case, predictions_ref=pred, prediction_store=Store(packet))
        accepted = ret.score_ret01_pair_objects(**call, native_receipt=receipt | {"receipt_sha256":fingerprint(receipt)})
        self.assertEqual(accepted["metrics"]["scoring_calls_max_per_query"], 18)
        self.assertEqual(accepted["metrics"]["candidate"], accepted["metrics"]["baseline"])
        self.assertFalse(accepted["primary_success"])
        for overrides in ({"projected_features_sha256":"2"*64}, {"driver_sha256":"2"*64},
                          {"scoring_calls":{qid:1 for qid in ret.QUERY_IDS}}, {"command_wall_ns":15_000_000_001}):
            bad = receipt | overrides
            with self.subTest(overrides=overrides), self.assertRaises(PermissionError):
                ret.score_ret01_pair_objects(**call,native_receipt=bad | {"receipt_sha256":fingerprint(bad)})
