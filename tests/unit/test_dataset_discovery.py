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

    def test_synthetic_generation_requires_an_affirmative_uncontradicted_request(self):
        from research.evaluation.dataset_discovery import SyntheticMovies, _source_intent

        goal = "Build a movie recommender."
        requests = (
            ("Generate synthetic data.", True, False),
            ("Create synthetic data.", True, False),
            ("Use synthetic data offline.", True, False),
            ("Do not generate synthetic data.", False, True),
            ("Never create synthetic data.", False, True),
            ("Avoid using synthetic data.", False, True),
            ("Do not under any circumstances generate synthetic data.", False, True),
            ("You must not ever create synthetic data.", False, True),
            ("If real data is unavailable, use synthetic data.", False, False),
            ("Use synthetic data only when the owner approves.", False, False),
            ("Can we use synthetic data?", False, False),
            ("Explain why researchers use synthetic data.", False, False),
            ("I wonder whether we use synthetic data.", False, False),
            ("Write a guide explaining how researchers use synthetic data.", False, False),
            ("Build a model that explains why other researchers are using synthetic data.", False, False),
            ("Please use synthetic data.", True, False),
            ("You may use synthetic data.", True, False),
            ("I explicitly authorize you to generate synthetic data.", True, False),
            ("Build a movie recommender using synthetic data offline.", True, False),
            ("Should we use synthetic data", False, False),
            ("Use synthetic data only with my approval.", False, False),
            ("Use synthetic data only as a last resort.", False, False),
            ("Prefer to use synthetic data.", False, False),
            ("Refrain from using synthetic data.", False, True),
            ("No reserved holdout rows; create synthetic data.", True, False),
            ("Do not generate or use synthetic data.", False, True),
            ("Use synthetic data. Never create new synthetic data.", True, True),
            ("Risks with synthetic data remain unclear.", False, False),
            ("Synthetic data is a separate option.", False, False),
            ("Use synthetic data. Do not generate datasets.", True, True),
            ("Use synthetic data. Never create synthetic examples.", True, True),
        )
        for clause, affirmative, denied in requests:
            with self.subTest(clause=clause):
                self.assertEqual(_source_intent(clause.casefold())[:2], (affirmative, denied))
                selected = public_development_source(plan(goal + " " + clause))
                if affirmative and not denied:
                    self.assertIs(selected, SyntheticMovies)
                else:
                    self.assertIsNot(selected, SyntheticMovies)
                    if affirmative or not denied:
                        self.assertIsNone(selected)

    def test_only_complete_user_constraints_and_clarifications_authorize_generation(self):
        from research.evaluation.dataset_discovery import SyntheticMovies

        draft = plan("Build a movie recommender. Can we use synthetic data?")
        draft.objective_understanding.interpretation.explicit_constraint_quotes = ["use synthetic data"]
        draft.objective_understanding.interpretation.declared_constraints = ["Use synthetic data."]
        self.assertIsNone(public_development_source(draft))
        draft.objective_understanding.clarification_answers = [
            SimpleNamespace(answer="Yes. Use synthetic data.") ]
        self.assertIs(public_development_source(draft), SyntheticMovies)
        draft.constraints = ["Refrain from using synthetic data."]
        self.assertIsNone(public_development_source(draft))
        approved = plan("Build a movie recommender.", constraints=["Use synthetic data."])
        self.assertIs(public_development_source(approved), SyntheticMovies)

    def test_pending_synthetic_consent_does_not_select_preparation(self):
        from unittest.mock import patch
        from research.evaluation.dataset_discovery import SyntheticMovies

        objective = "Build a movie recommender."
        with patch.object(SyntheticMovies, "fetch_bundle") as prepare:
            for text in ("Use synthetic data once I confirm.",
                         "Use synthetic data only upon approval.",
                         "Use synthetic data. Wait before generating anything."):
                with self.subTest(text=text):
                    source = public_development_source(plan(f"{objective} {text}"))
                    if source is not None:
                        source.fetch_bundle()
                    self.assertIsNone(source)
            prepare.assert_not_called()
        self.assertIs(public_development_source(plan(f"{objective} Use synthetic data.")), SyntheticMovies)

    def test_reviewed_denial_or_unmet_condition_cannot_enable_synthetic_retrieval(self):
        objective = "Compare memory retrieval strategies."
        for answer in ("If measured logs are unavailable, create synthetic sessions.",
                       "You must not ever create synthetic sessions."):
            with self.subTest(answer=answer):
                draft = plan(objective, [])
                draft.objective_understanding.clarification_answers = [SimpleNamespace(answer=answer)]
                self.assertIsNone(public_development_source(draft))
        from research.evaluation.dataset_discovery import RetrievalSource

        for action in ("create simulated histories", "simulate historical sessions",
                       "synthesize sessions", "create test scenarios"):
            with self.subTest(action=action):
                self.assertIsInstance(public_development_source(plan(objective + f" Please {action}.", [])),
                                      RetrievalSource)
                self.assertIsNone(public_development_source(plan(objective + f" If approved, {action}.", [])))
                self.assertIsNone(public_development_source(plan(objective + f" Can we {action}?", [])))
                self.assertIsNone(public_development_source(plan(objective + f" Explain why teams {action}.", [])))
                self.assertIsNone(public_development_source(plan(objective + f" I wonder whether teams {action}.", [])))
                self.assertIsNone(public_development_source(plan(objective + f" Please {action} only as a fallback.", [])))
                self.assertIsNone(public_development_source(plan(
                    objective + f" Please do not, under any circumstances, {action}.", [])))
        draft = plan(objective + " Create synthetic sessions.", [])
        draft.objective_understanding.interpretation.declared_constraints = [
            "Do not under any circumstances generate synthetic sessions."]
        self.assertIsNone(public_development_source(draft))

    def test_real_public_source_remains_eligible_with_no_synthetic_or_sandbox_network(self):
        from unittest.mock import patch
        from research.evaluation.dataset_discovery import source_diagnosis
        from research.evaluation.public_catalog import CatalogRequest, HOST

        objective = "Use public UCI measured data to predict a scalar."
        restriction = ("Do not use reserved holdout rows, network access from the sandbox, "
                       "new dependencies, or synthetic observations.")
        need = SimpleNamespace(resource="Public UCI measured dataset", purpose="Fit a regression",
                               required=True, kind="development_dataset")
        scope = Scope.parse(uuid4(), uuid4())
        with patch.dict("os.environ", {"RECURSION_DATASET_PUBLIC_HOSTS": HOST}):
            accepted = plan(objective + " " + restriction, [need])
            self.assertIsInstance(public_development_source(accepted, include_catalog=True), CatalogRequest)
            self.assertEqual(source_diagnosis(accepted, scope)[0], "DATASET_CATALOG_AVAILABLE")
            for extra in ("Do not use external data.", "Do not use internet.",
                          "Do not use public datasets or synthetic observations.",
                          "Do not use synthetic observations or external downloads.",
                          "Use synthetic observations. " + restriction):
                with self.subTest(extra=extra):
                    blocked = plan(objective + " " + extra, [need])
                    self.assertIsNone(public_development_source(blocked, include_catalog=True))
        self.assertIsNone(public_development_source(accepted, include_catalog=True))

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

class ExplicitVersionTests(TestCase):
    def test_only_positive_user_instructions_bind_exact_version(self):
        from uuid import uuid4
        from research.evaluation.dataset_discovery import requested_development_versions

        first, second = uuid4(), uuid4()
        fixture = SimpleNamespace(objective="Compare MAE on frozen development inputs.",
                                  constraints=[], objective_understanding=SimpleNamespace(
                                      interpretation=SimpleNamespace(needs=[SimpleNamespace(resource=str(second))]),
                                      clarification_answers=[]))
        self.assertEqual(requested_development_versions(fixture), ())
        fixture.objective_understanding.clarification_answers = [
            SimpleNamespace(answer=f"Use the existing registered UCI Concrete Compressive Strength version {first}, with its approved split."),
            SimpleNamespace(answer=f"Do not use the existing frozen dataset version {second}."),
        ]
        self.assertEqual(requested_development_versions(fixture), (first,))
        fixture.constraints = [f"Use the existing frozen dataset version {second}."]
        self.assertEqual(requested_development_versions(fixture), (second, first))

    def test_use_only_this_projects_exact_frozen_version(self):
        from research.evaluation.dataset_discovery import requested_development_versions

        existing = uuid4()
        for apostrophe in ("'", "’"):
            with self.subTest(apostrophe=apostrophe):
                wording = (f"Use only this project{apostrophe}s existing approved measurement dataset "
                           f"version {existing}, keeping its split unchanged.")
                self.assertEqual(requested_development_versions(plan(wording)), (existing,))
                negated = "Do not " + wording[0].lower() + wording[1:]
                self.assertEqual(requested_development_versions(plan(negated)), ())
                from unittest.mock import patch
                from research.evaluation.public_catalog import CatalogRequest, HOST

                need = SimpleNamespace(resource="UCI measurements", purpose="Fit",
                                       required=True, kind="development_dataset")
                with patch.dict("os.environ", {"RECURSION_DATASET_PUBLIC_HOSTS": HOST}):
                    catalog_request = plan("Predict a scalar using public UCI measured data.", [need])
                    self.assertIsInstance(public_development_source(catalog_request, include_catalog=True),
                                          CatalogRequest)
                    malformed = plan(catalog_request.objective + " " +
                                     wording.replace(str(existing), "unknown"), [need])
                    self.assertIsNone(public_development_source(malformed, include_catalog=True))

    def test_multiple_ids_in_one_directive_and_negated_prefix(self):
        from uuid import uuid4
        from research.evaluation.dataset_discovery import requested_development_versions

        first, second = uuid4(), uuid4()
        plan = SimpleNamespace(objective=f"Use frozen dataset version {first} or {second}.")
        self.assertEqual(requested_development_versions(plan), (first, second))
        plan.objective = f"Use existing but not frozen dataset version {first}."
        self.assertEqual(requested_development_versions(plan), ())
