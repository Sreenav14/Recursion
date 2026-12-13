import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.api.durable_content import PostgresContentCatalog
from research.evaluation import noaa_monthly_co, noaa_monthly_co2
from research.evaluation.dataset_discovery import project_dataset_name, public_development_source
from research.kernel import Problem, Scope


def plan(objective, needs=None, **options):
    interpretation = SimpleNamespace(needs=needs)
    return SimpleNamespace(objective=objective, python_evaluation_draft=True, development_dataset=None,
                           superseded_by_id=None, objective_understanding=SimpleNamespace(
                               interpretation=interpretation), **options)


def observations(missing=()):
    header = """# contact_parameter: CO CCGG (Individual Flasks)
# description_site-code: mlo
# description_project-abbr: ccg_surface
# description_strategy-abbr: flask
# data_fields: site year month value
"""
    return (header + "".join(f"MLO {2021+i//12} {1+i%12} {80+i}\n"
                             for i in range(60) if i not in missing)).encode()


class DatasetDiscoveryTests(TestCase):
    def test_explicit_scenario_generation_with_empty_planner_needs(self):
        objective = "Create datasets and test scenarios for memory retrieval across multi-agent sessions with contradictory decisions."
        source = public_development_source(plan(objective, []))
        bundle = json.loads(source.fetch_bundle())
        self.assertEqual(bundle["source"]["origin"], "synthetic")
        self.assertEqual(source.fetch_bundle(), public_development_source(plan(objective, [])).fetch_bundle())
        features = bundle["features"]
        for query, case in zip(features["development"], bundle["development_cases"], strict=True):
            self.assertNotIn("target", query)
            latest = {}
            for ident, _, _, subject, field, _, action in features["sessions"][query["session"]]:
                if subject == query["subject"] and action == "confirm":
                    latest[field] = ident
            self.assertEqual(set(case["target"]), set(latest.values()))
        for blocked in ("Do not generate datasets.", "Only use real records.", "Avoid synthetic examples."):
            self.assertIsNone(public_development_source(plan(objective, [], constraints=[blocked])))
        self.assertIsNone(public_development_source(plan("Compare agent memory retrieval algorithms.", [])))

    def test_project_reference_from_clarification_has_priority_and_cannot_fall_back(self):
        draft = plan("Forecast NOAA Mauna Loa monthly CO2")
        review = draft.objective_understanding
        review.clarification_answers = [SimpleNamespace(answer='Use project dataset "Site logs"')]
        draft.constraints = ['Project dataset: "Site logs"']
        self.assertEqual(project_dataset_name(draft), "Site logs")
        self.assertIsNone(public_development_source(draft))
        for answer in ('Use project dataset "Other"', 'Avoid project dataset "Site logs"', "Use project dataset"):
            review.clarification_answers = [SimpleNamespace(answer=answer)]
            self.assertIsNone(project_dataset_name(draft))
            self.assertIsNone(public_development_source(draft))

    def test_reviewed_private_or_synthetic_need_cannot_trigger_public_fallback(self):
        for resource in ("Local observations", "Uploaded dataset", "Synthetic monthly data", "Internal measurements"):
            need = SimpleNamespace(resource=resource, purpose="Compare forecasts", required=True)
            self.assertIsNone(public_development_source(plan("Forecast NOAA Mauna Loa monthly CO2", [need])))

    def test_unrelated_need_cannot_complete_an_incomplete_dataset_request(self):
        needs = [SimpleNamespace(resource="Movie ratings", purpose="Prepare a sample", required=True),
                 SimpleNamespace(resource="Ranking methodology", purpose="Discuss design", required=True)]
        self.assertIsNone(public_development_source(plan("Study movies", needs)))

    def test_review_completes_request_without_changing_target(self):
        need = SimpleNamespace(resource="NOAA Mauna Loa monthly observations", purpose="Verify forecasts", required=True)
        self.assertIs(public_development_source(plan("Forecast CO₂", [need])), noaa_monthly_co2)
        self.assertIs(public_development_source(plan("Forecast carbon monoxide", [need])), noaa_monthly_co)
        for objective in ("Forecast CO₂ and CO", "Forecast retail sales", "Describe carbon monoxide"):
            self.assertIsNone(public_development_source(plan(objective, [need])))
        need.required = False
        self.assertIsNone(public_development_source(plan("Forecast CO₂", [need])))

    def test_no_discovery_for_self_contained_pending_or_restricted_plans(self):
        goal = "Forecast NOAA Mauna Loa monthly CO2"
        for item in (plan(goal, []), plan(goal, objective_review_pending=True),
                     plan(goal, constraints=["No external downloads"]), plan(goal + " offline")):
            self.assertIsNone(public_development_source(item))

    def test_sparse_sampling_uses_only_previous_observed_years(self):
        bundle = json.loads(noaa_monthly_co.prepare_bundle(observations({37, 38})))
        rows = bundle["features"]["development"]
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["features"][-2:], [12, 116])
        self.assertEqual(rows[1]["features"][-2:], [24, 105])
        self.assertTrue(all("target" not in row for row in rows))
        self.assertEqual(bundle["development_cases"][1]["target"], 129)
        self.assertLess(bundle["features"]["training"][-1]["sample_id"], rows[0]["sample_id"])

    def test_invalid_station_missing_targets_and_duplicate_months_are_rejected(self):
        raw = observations()
        for value in (observations({25, 37}), observations({49}), raw.replace(b"mlo", b"other"),
                      raw.replace(b"CO CCGG", b"CO2 CCGG"), raw + b"MLO 2024 1 32\n"):
            with self.assertRaises(ValueError):
                noaa_monthly_co.prepare_bundle(value)

    def test_reuse_skips_download_and_concurrent_writes_converge(self):
        scope = Scope.parse(uuid4(), uuid4())
        catalog = PostgresContentCatalog(None)
        existing = uuid4()
        catalog.dataset_imports = Mock(return_value=[existing])
        cursor = Mock()

        def write(*args, preflight, prepare):
            return args[-1](cursor, prepare(preflight(cursor)))

        catalog._write = write
        for results, calls in (([(existing,), (existing,)], 0), ([None, (True,), (existing,)], 1)):
            cursor.fetchone.side_effect = results
            fetch = Mock(return_value=noaa_monthly_co.prepare_bundle(observations()))
            self.assertEqual(catalog.discover_development_inputs(scope, None, "key", "CO", noaa_monthly_co.SOURCE,
                                                                  fetch), existing)
            self.assertEqual(fetch.call_count, calls)
        cursor.fetchone.side_effect = [None, (True,)]
        with self.assertRaises(Problem):
            catalog.discover_development_inputs(scope, None, "key", "CO2", noaa_monthly_co2.SOURCE, fetch)
