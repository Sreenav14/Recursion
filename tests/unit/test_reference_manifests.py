"""References use only pinned training data and emit evaluator-compatible predictions."""

from collections import Counter
from hashlib import sha256
import json
import unittest

from research.evaluation.baseline_intent import generated_reference_intent, requires_selected_reference
from research.evaluation.movie_ranking import synthetic_bundle
from research.evaluation.noaa_monthly_co import package_monthly_observations
from research.evaluation.noaa_monthly_co2 import SOURCE as MONTHLY_SOURCE
from research.evaluation.reference_manifests import (
    PERSISTENCE, POPULARITY, SEASONAL_LAG, propose_development_reference, reference_manifest_from_pins,
)
from research.evaluation.research_metrics import ResearchMetricSpec
from research.evaluation.scalar_reference_proposal import scalar_reference_feature_schema
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import fingerprint


def _feature_bytes(features):
    return json.dumps(features, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _propose(bundle, method, metric, period=None):
    data = _feature_bytes(bundle["features"])
    return propose_development_reference(feature_bytes=data, feature_schema=bundle["feature_schema"],
                                        feature_sha256=sha256(data).hexdigest(), method=method,
                                        metric=metric, period=period)


def _predictions(proposal, features):
    manifest = json.loads(proposal.manifest_bytes)
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=proposal.workspace_version_sha256)
    namespace = {"__name__": "baseline"}
    exec(workspace.files[0].content, namespace)
    return namespace["predict"](_feature_bytes(features))


class ReferenceManifestTests(unittest.TestCase):
    def test_condition_after_comparator_is_not_dropped_as_reporting_text(self):
        for text, ranking in (
            ("Compare with training-set median only if independently approved.", False),
            ("Use last training observation unless original baseline available.", False),
            ("Use the last training observation as the baseline, only if approved.", False),
            ("Use the last training observation as the baseline, provided that it passes review.", False),
            ("Use popularity as the baseline, but only when the reviewer approves.", True),
            ("Use training-only median as the baseline only if approved; score by MAE.", False),
        ):
            with self.subTest(text=text):
                self.assertIsNone(generated_reference_intent(text, ranking=ranking))
                self.assertTrue(requires_selected_reference(text))
        statement = "Use the last training observation as the baseline"
        for ending in (".", ". If it loses, report limitations.", ", and if it loses, report limitations."):
            self.assertEqual(generated_reference_intent(statement + ending, ranking=False), (PERSISTENCE, None))

    def test_condition_before_comparator_never_authorizes_a_default(self):
        for condition in (
            "If the approved reference cannot be loaded, compare against the last training observation.",
            "If the median has been independently approved, compare against the training-set median baseline using MAE.",
            "Provided that the seasonal data have been cleared, compare against the same month of the previous year.",
        ):
            for parts in ((condition, None, None), ("Use MAE.", [{"answer": condition}], None),
                          ("Use MAE.", None, [condition])):
                with self.subTest(parts=parts):
                    self.assertIsNone(generated_reference_intent(*parts, ranking=False))
                    self.assertTrue(requires_selected_reference(*parts))
        ordinary = "Compare against the last training observation. If it loses, report limitations."
        self.assertEqual(generated_reference_intent(ordinary, ranking=False), (PERSISTENCE, None))
    def test_explicit_variable_lag_is_selected_without_dataset_specific_default(self):
        for period in (1, 6, 12, 24, 120):
            with self.subTest(period=period):
                self.assertEqual(generated_reference_intent(
                    f"Compare against a {period}-month seasonal lag on the frozen observations.",
                    ranking=False), (SEASONAL_LAG, period))
        for period in (0, 121, 500):
            self.assertIsNone(generated_reference_intent(
                f"Compare against a {period}-month seasonal lag.", ranking=False))
        self.assertIsNone(generated_reference_intent(
            "Compare against a 6-month seasonal lag or persistence.", ranking=False))

    def test_constant_persistence_uses_exact_existing_last_observation_recipe(self):
        clause = "constant persistence using the last valid training observation"
        negative_scope = " The evaluator owns development labels; no sandbox internet or extra dependencies."
        self.assertEqual(generated_reference_intent(
            f"Compare the candidate against {clause}." + negative_scope, ranking=False), (PERSISTENCE, None))
        self.assertEqual(generated_reference_intent(
            "Compare the candidate against the last training observation." + negative_scope, ranking=False),
            (PERSISTENCE, None))
        self.assertTrue(requires_selected_reference(f"Compare against {clause}."))
        for wording in (
            f"Compare against {clause} or a 12-month seasonal lag.",
            f"Compare against {clause}. Compare against a 12-month seasonal lag.",
            f"Compare against {clause}. Do not use persistence.",
            f"Compare against {clause}. Avoid the last valid training observation.",
            f"Compare against {clause} using only hand-selected data.",
            "Compare against constant persistence using the last valid development observation.",
        ):
            with self.subTest(wording=wording):
                self.assertIsNone(generated_reference_intent(wording, ranking=False))
        self.assertIsNone(generated_reference_intent(f"Compare against {clause}.", ranking=True))

    def test_modified_comparator_remains_unresolved_instead_of_selecting_plain_recipe(self):
        for objective, ranking in (
            ("Compare against the last observation using exponential smoothing.", False),
            ("Compare against popularity using the past 30 days.", True),
            ("Compare against popularity over the past 30 days.", True),
            ("Use the last observation as the baseline using exponential smoothing.", False),
            ("Use popularity as the baseline over the past 30 days.", True),
            ("Use item popularity as the baseline after excluding interactions older than 30 days.", True),
            ("Use item popularity as the baseline, but limit training to the past 30 days.", True),
            ("Use the last observation as the baseline, adjusted by exponential smoothing.", False),
            ("Compare against a 12-month seasonal lag using only manually curated training data.", False),
        ):
            with self.subTest(objective=objective):
                self.assertIsNone(generated_reference_intent(objective, ranking=ranking))
                self.assertTrue(requires_selected_reference(objective))
        self.assertEqual(generated_reference_intent(
            "Compare against the last training observation on the frozen development cohort.",
            ranking=False), (PERSISTENCE, None))
        self.assertEqual(generated_reference_intent(
            "Compare against training-only item popularity.", ranking=True), (POPULARITY, None))
        self.assertEqual(generated_reference_intent(
            "Use the last training observation as the baseline, and report MAE.",
            ranking=False), (PERSISTENCE, None))

    def test_reporting_mention_keeps_explicit_previous_year_comparator(self):
        objective = (
            "Forecast monthly Mauna Loa atmospheric CO2 using the public NOAA monthly average CO2 dataset. "
            "Build a Python forecasting model using earlier monthly observations. "
            "Compare against the same month of the previous year on the latest 12 available months. "
            "Minimize MAE in ppm."
        )
        for suffix in ("", " Report the error, whether the model improved over the seasonal baseline, and limitations."):
            with self.subTest(suffix=suffix):
                self.assertEqual(generated_reference_intent(objective + suffix, ranking=False), (SEASONAL_LAG, 12))
        self.assertEqual(generated_reference_intent(
            "Use the same month last year for the baseline.", ranking=False), (SEASONAL_LAG, 12))
        self.assertEqual(generated_reference_intent(
            "Benchmark the new model against a 6-month seasonal lag.", ranking=False), (SEASONAL_LAG, 6))

    def test_delegated_comparison_does_not_override_named_comparators(self):
        objective = "Compare alternatives against suitable baselines, and report findings."
        self.assertFalse(requires_selected_reference(objective))
        self.assertTrue(requires_selected_reference(objective, constraints=["Use a linear baseline."]))
        self.assertTrue(requires_selected_reference("Compare against suitable baselines, including linear regression."))
        self.assertTrue(requires_selected_reference("Compare against an existing comparator."))

    def test_training_only_provenance_is_not_a_named_baseline(self):
        self.assertFalse(requires_selected_reference(
            "Compare a reproducible candidate with a simple training-only baseline "
            "using independently scored MAE on unseen development records."))
        for text in (
            "Compare against a training-only linear regression baseline.",
            "Compare against a training-only baseline using Ridge.",
            "Compare against a simple training-only baseline using MAE or an asymmetric loss.",
            "Compare against a training-only baseline with an externally pretrained model.",
        ):
            with self.subTest(text=text):
                self.assertTrue(requires_selected_reference(text))


    def test_delegated_training_comparator_preserves_group_split_tail(self):
        text = ("Compare a reproducible candidate with a simple training-only baseline by independently "
                "scored MAE, keeping complete entity groups separate across training and development.")
        self.assertFalse(requires_selected_reference(text))
        self.assertTrue(requires_selected_reference(text.replace("baseline by", "ridge baseline by")))
        self.assertTrue(requires_selected_reference(text[:-1] + " or use Ridge."))

    def test_canonical_training_target_median_only_for_compatible_explicit_loss(self):
        objective = "Conduct reproducible experiments against appropriate baselines. Compare MAE."
        exact = [{"answer": "Use the already approved CPU-only Python runtime, training-target median "
                            "baseline and independent development MAE."}]
        self.assertFalse(requires_selected_reference(objective, exact))
        for text in (
            "Use a conditional training-target median as the baseline.",
            "Use a median by feature group as the baseline.",
            "Use training-target median as the baseline. Compare RMSE.",
            "Use training-target median as the baseline. Never use a median.",
            "Use training-target median as the baseline. Compare against Ridge.",
        ):
            with self.subTest(text=text):
                self.assertTrue(requires_selected_reference(objective, [{"answer": text}]))
        self.assertTrue(requires_selected_reference(
            "Use training-target median as the baseline.", [{"answer": "Compare RMSE instead."}]))

    def test_training_set_median_with_exact_scoring_tail_is_not_custom(self):
        text = ("Compare against the training-set median using independently scored MAE "
                "on the frozen development cohort. Fit regularized polynomial models.")
        self.assertFalse(requires_selected_reference(text))
        for modified in (text.replace("training-set median", "conditional training-set median"),
                         text.replace("MAE", "RMSE"),
                         text.replace("cohort.", "cohort or use Ridge."),
                         text + " Use Ridge for the baseline."):
            self.assertTrue(requires_selected_reference(modified))

    def test_training_set_median_accepts_scoring_the_same_bounded_count(self):
        text = ("Compare with the training-set median by independently scoring MAE "
                "on the same 215 development cases.")
        self.assertFalse(requires_selected_reference(text))
        for alternative in (
            text.replace("215", "1001"), text.replace("development", "external"),
            text.replace("training-set median", "groupwise training-set median"),
            text.replace("development cases.", "development cases or validate Ridge."),
            text.replace("MAE", "RMSE"),
            text + " The baseline should be Ridge.",
        ):
            self.assertTrue(requires_selected_reference(alternative))

    def test_unsupported_explicit_reference_is_never_replaced_by_popularity(self):
        for text in (
            "Benchmark against matrix factorization.",
            "Use matrix factorization for the baseline.",
            "Use a random ranker baseline.",
            "The comparator should be a nearest-neighbor model.",
        ):
            for args in ((text, None, None), ("Evaluate NDCG@10.", [{"answer": text}], None),
                         ("Evaluate NDCG@10.", None, [text])):
                with self.subTest(args=args):
                    self.assertTrue(requires_selected_reference(*args))
                    self.assertIsNone(generated_reference_intent(*args, ranking=True))
        self.assertIsNone(generated_reference_intent(
            "Compare against item popularity. Use matrix factorization for the baseline.", ranking=True))
        self.assertEqual(generated_reference_intent(
            "Benchmark against item popularity. Report limitations.", ranking=True), (POPULARITY, None))
        self.assertEqual(generated_reference_intent(
            "Measure Recall@10 on the development observations.", ranking=True), (POPULARITY, None))


    def test_comparator_exclusions_do_not_become_approved_recipe_choices(self):
        seasonal = "Compare against 12-month seasonal lag."
        cases = (
            ("Do not compare against 12-month seasonal lag.", None, None, False),
            (seasonal, None, ["Never use 12-month seasonal lag."], False),
            (seasonal, [{"answer": "The seasonal lag must not be used."}], None, False),
            (seasonal + " Instead use a neural network for comparison.", None, None, False),
            ("Rank items. Do not rank by item counts.", None, None, True),
            ("Evaluate Recall@10 without a reference.", None, None, True),
            ("Do not use a median baseline; use a selected external comparator.", None, None, False),
            ("Evaluate Recall@10.", [{"answer": "Do not use item popularity."}], None, True),
        )
        for objective, answers, constraints, ranking in cases:
            with self.subTest(objective=objective, answers=answers, constraints=constraints):
                self.assertIsNone(generated_reference_intent(objective, answers, constraints, ranking=ranking))
                self.assertTrue(requires_selected_reference(objective, answers, constraints))
        self.assertEqual(generated_reference_intent(
            seasonal + " Do not open the network.", ranking=False), (SEASONAL_LAG, 12))
        self.assertEqual(generated_reference_intent(
            "Rank items. Do not open the network.", ranking=True), (POPULARITY, None))

    def monthly_bundle(self):
        observations = {2020 * 12 + i: 400.0 + i for i in range(48)}
        return json.loads(package_monthly_observations(b"test", observations, source=MONTHLY_SOURCE))

    def test_monthly_references_use_exact_training_observations(self):
        bundle = self.monthly_bundle()
        metric = ResearchMetricSpec("rmse")
        training = bundle["features"]["training"]
        observations = {row["features"][0]: row["target"] for row in training}
        development = bundle["features"]["development"]
        for method, period, expected in (
            (PERSISTENCE, None, [observations[max(observations)]] * len(development)),
            (SEASONAL_LAG, 12, [observations[row["features"][0] - 12] for row in development]),
            (SEASONAL_LAG, 24, [observations[row["features"][0] - 24] for row in development]),
        ):
            with self.subTest(method=method, period=period):
                proposal = _propose(bundle, method, metric, period)
                self.assertEqual(expected, _predictions(proposal, bundle["features"]))
                self.assertEqual(proposal, reference_manifest_from_pins(
                    method=method, feature_sha256=proposal.feature_sha256, training_sha256=proposal.training_sha256,
                    metric=metric, period=period,
                ))

    def test_seasonal_does_not_substitute_persistence_or_another_period(self):
        bundle = self.monthly_bundle()
        training = bundle["features"]["training"]
        training.pop()
        bundle["feature_schema"] = scalar_reference_feature_schema(fingerprint(training))
        with self.assertRaisesRegex(ValueError, "exact seasonal lag"):
            _propose(bundle, SEASONAL_LAG, ResearchMetricSpec("mae"), 12)
        _propose(bundle, SEASONAL_LAG, ResearchMetricSpec("mae"), 24)
        with self.assertRaisesRegex(ValueError, "exact supported month lag"):
            _propose(bundle, SEASONAL_LAG, ResearchMetricSpec("mae"))

    def test_monthly_training_cannot_include_future_targets(self):
        bundle = self.monthly_bundle()
        data = bundle["features"]
        data["training"].append(data["development"].pop() | {"target": 1})
        bundle["feature_schema"] = scalar_reference_feature_schema(fingerprint(data["training"]))
        with self.assertRaisesRegex(ValueError, "all precede"):
            _propose(bundle, PERSISTENCE, ResearchMetricSpec("mae"))

    def test_popularity_uses_frozen_training_counts_and_per_query_allowlist(self):
        bundle = json.loads(synthetic_bundle())
        metric = ResearchMetricSpec("ndcg_at_k", 3)
        proposal = _propose(bundle, POPULARITY, metric)
        features = bundle["features"]
        counts = Counter(str(row[1]) for row in features["training"])
        expected = [sorted(row["candidate_ids"], key=lambda item: (-counts[item], int(item)))[:3]
                    for row in features["development"]]
        self.assertEqual(expected, _predictions(proposal, features))
        self.assertEqual(proposal, reference_manifest_from_pins(
            method=POPULARITY, feature_sha256=proposal.feature_sha256,
            training_sha256=proposal.training_sha256, metric=metric,
        ))
        changed_metric = _propose(bundle, POPULARITY, ResearchMetricSpec("ndcg_at_k", 4))
        self.assertNotEqual(changed_metric.manifest_sha256, proposal.manifest_sha256)
        with self.assertRaisesRegex(ValueError, "Unexpected development feature input"):
            _predictions(proposal, features | {"origin": "changed"})

    def test_popularity_rejects_labels_and_short_candidate_sets(self):
        bundle = json.loads(synthetic_bundle())
        query = bundle["features"]["development"][0]
        original = query["candidate_ids"]
        query["candidate_ids"] = original[:1]
        with self.assertRaisesRegex(ValueError, "requested cutoff"):
            _propose(bundle, POPULARITY, ResearchMetricSpec("recall_at_k", 2))
        query["candidate_ids"] = original
        query["target"] = {original[0]: 1}
        bundle["features"]["development"] = [query]
        with self.assertRaisesRegex(ValueError, "unlabeled query"):
            _propose(bundle, POPULARITY, ResearchMetricSpec("recall_at_k", 2))
