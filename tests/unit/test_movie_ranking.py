import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from research.evaluation import movie_ranking
from research.evaluation.research_metrics import MAX_PUBLIC_INPUT_BYTES, MAX_SAMPLES
from research.evaluation.dataset_discovery import SyntheticMovies, project_dataset_name, public_development_source


def draft(objective):
    return SimpleNamespace(objective=objective, python_evaluation_draft=True, development_dataset=None,
                           superseded_by_id=None)


class MovieRankingTests(TestCase):
    def test_movie_intent_selects_only_compatible_data(self):
        goal = "So I have to create a movie recomendation algorithm which should be more powerful than netflix, you can try something like two tower algorithm"
        self.assertIs(public_development_source(draft(goal)), movie_ranking)
        for suffix in (" offline", " without MovieLens", " for commercial use", " on MovieLens 25M",
                       " on the Netflix Prize dataset", " using RMSE", " without synthetic data"):
            self.assertIsNone(public_development_source(draft(goal + suffix)), suffix)
        self.assertIsNone(public_development_source(draft("Build a book recommender")))
        self.assertIsNone(public_development_source(draft("Review a film script")))
        self.assertIs(public_development_source(draft("Build a movie recommender using synthetic data offline")),
                      SyntheticMovies)

    def test_review_can_complete_intent_but_an_unrelated_need_cannot_trigger_a_download(self):
        plan = draft("Study movies")
        need = SimpleNamespace(resource="Comparable movie recommendation benchmark data and baseline results",
                               purpose="Compare approaches", required=True)
        review = SimpleNamespace(interpretation=SimpleNamespace(needs=[need]), clarification_answers=[])
        plan.objective_understanding = review
        self.assertIs(public_development_source(plan), movie_ranking)
        review.clarification_answers = [SimpleNamespace(answer="No internet access")]
        self.assertIsNone(public_development_source(plan))
        review.clarification_answers = []
        plan.constraints = ["Use only the project documents"]
        self.assertIsNone(public_development_source(plan))
        plan.constraints = []
        need.resource = "Access to a journal"
        plan.objective = "Build a film recommender"
        self.assertIsNone(public_development_source(plan))
        need.resource = "MovieLens"
        need.required = False
        self.assertIsNone(public_development_source(plan))

    def test_project_request_does_not_fall_back_to_network(self):
        plan = draft('Build a movie recommender. Use project dataset "My ratings"')
        self.assertEqual(project_dataset_name(plan), "My ratings")
        self.assertIsNone(public_development_source(plan))
        plan.external_references = ["dataset: Another dataset"]
        self.assertIsNone(project_dataset_name(plan))
        self.assertIsNone(public_development_source(plan))

    def test_synthetic_is_reproducible_and_keeps_targets_separate(self):
        with patch("research.evaluation.movie_ranking._approved_connection") as network:
            content = SyntheticMovies.fetch_bundle()
            self.assertEqual(content, SyntheticMovies.fetch_bundle())
            network.assert_not_called()
        data = json.loads(content)
        self.assertEqual(data["source"]["origin"], "synthetic")
        features = data["features"]
        self.assertLessEqual(len(json.dumps(features, separators=(",", ":")).encode()), MAX_PUBLIC_INPUT_BYTES)
        self.assertLessEqual(len(data["development_cases"]), MAX_SAMPLES)
        self.assertNotIn("target", json.dumps(features))
        self.assertEqual(len(features["training"]), 4000)
        seen = {(user, movie) for user, movie, _ in features["training"]}
        for row, case in zip(features["development"], data["development_cases"], strict=True):
            self.assertEqual(row["sample_id"], case["sample_id"])
            self.assertEqual(row["candidate_ids"], case["candidate_ids"])
            self.assertTrue(set(case["target"]) <= set(row["candidate_ids"]))
            self.assertTrue(all((row["user"], int(movie)) not in seen for movie in row["candidate_ids"]))

    def test_tampered_release_and_duplicate_interactions_fail_closed(self):
        with patch("research.evaluation.movie_ranking._approved_connection") as connect:
            connection = MagicMock()
            connect.return_value = SimpleNamespace(path="/ratings"), connection
            response = connection.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read.return_value = b"x" * movie_ranking.SIZE
            with self.assertRaisesRegex(ValueError, "release"):
                movie_ranking.fetch_bundle()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            movie_ranking.prepare_ranking([(1, 2, 3, 1), (1, 2, 4, 2)], "0" * 64)
