import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from research.evaluation.dataset_discovery import (
    discovery_digest, public_development_source, source_diagnosis, verified_dataset_label,
)
from research.evaluation.catalog_table import grouping_requested
from research.evaluation.public_catalog import CatalogRequest, HOST, ROOT, resolve_catalog
from research.kernel import Problem
from .test_dataset_discovery import plan


@patch.dict("os.environ", {"RECURSION_DATASET_PUBLIC_HOSTS": HOST})
class CatalogTests(TestCase):
    def setUp(self):
        self.plan = plan("Predict tidal height using public measurements", [
            SimpleNamespace(resource="Tidal height data", required=True, kind="development_dataset",
                            purpose="Fit a prediction model")])
        self.record = {"uci_id": 42, "name": "Tidal Height", "tasks": ["Regression"],
                       "data_url": ROOT + "/static/public/42/data.csv", "index_col": ["id"],
                       "repository_url": ROOT + "/dataset/42/tidal+height", "has_missing_values": "no",
                       "num_instances": 5, "num_features": 1, "characteristics": ["Multivariate"],
                       "variables": [{"role": role, "name": name, "type": "Integer"}
                                     for role, name in zip(["ID", "Feature", "Target"], ["id", "x", "height"])]}

    def responses(self):
        return [json.dumps({"data": [{"id": 42, "name": self.record["name"]}]}).encode(),
                json.dumps({"data": self.record}).encode(),
                b'<a href="https://creativecommons.org/licenses/by/4.0/legalcode">Creative Commons Attribution</a>',
                b"id,x,height\n101,1,2\n102,2,3\n103,3,4\n104,4,5\n105,5,6\n"]

    def test_readiness_is_local_and_download_is_bound_to_source(self):
        with patch("research.evaluation.public_catalog._read", side_effect=self.responses()) as read:
            self.assertEqual(source_diagnosis(self.plan, None)[0], "DATASET_CATALOG_AVAILABLE")
            request = public_development_source(self.plan, include_catalog=True)
            self.assertIsInstance(request, CatalogRequest)
            read.assert_not_called()
            table = resolve_catalog(request)
        data = json.loads(table.content)
        self.assertTrue(all(len(row["features"]) == 1 for row in data["features"]["training"]))
        digest = discovery_digest(table, table.SOURCE)
        self.assertEqual(verified_dataset_label(digest, declaration=data["source"], title=table.NAME), table.NAME)
        self.assertIsNone(verified_dataset_label(digest, declaration=data["source"], title="Another title"))

    def test_user_restrictions_win(self):
        for restriction in ("Offline only", "Use only project datasets", "No downloads"):
            self.plan.constraints = [restriction]
            self.assertIsNone(public_development_source(self.plan, include_catalog=True))

    def test_untrusted_destination_ambiguous_match_and_missing_license_stop_before_download(self):
        request = public_development_source(self.plan, include_catalog=True)
        for index, value in [(0, b'{"data":[]}'), (1, json.dumps({"data": self.record | {
                "data_url": "https://unapproved.example/test.csv"}}).encode()), (2, b"unknown terms")]:
            responses = self.responses()
            responses[index] = value
            with patch("research.evaluation.public_catalog._read", side_effect=responses) as read:
                with self.assertRaises(Problem):
                    resolve_catalog(request)
                self.assertEqual(read.call_count, index + 1)

    def test_repeated_measurements_use_non_temporal_predictors_without_dropping_time(self):
        fields = [("left", "g/m^3"), ("right", "g/m\u00b3"), ("duration", "hour"), ("height", "cm")]
        self.record.update(num_instances=12, num_features=3, index_col=None, target_col=["height"],
                           variables=[{"role": "Target" if name == "height" else "Feature",
                                       "name": name, "units": unit, "type": "Integer"}
                                      for name, unit in fields])
        responses = self.responses()
        responses[-1] = ("left,right,duration,height\n" + "".join(
            f"{i}.5,2,{hour},{i+hour}\n" for i in range(6) for hour in [1,2])).encode()
        request = CatalogRequest("Estimate tidal height for unseen data", ("Tidal height",))
        with patch("research.evaluation.public_catalog._read", side_effect=responses):
            table = resolve_catalog(request)
        data = json.loads(table.content)
        split = data["source"]["split"]
        self.assertEqual(split["group_indices"], [0, 1])
        self.assertEqual(split["units"], ["g/m3", "g/m3", "hour", "cm"])
        self.assertEqual(split["counts"], [8, 2, 2])
        self.assertEqual(data["source"]["coverage"]["fractional_integers"], 12)
        groups = [{tuple(row["features"][:2]) for row in rows} for rows in data["features"].values()]
        self.assertFalse(groups[0] & groups[1])
        self.assertNotIn("final", data["features"])

    def test_explicit_composite_grouping_never_guesses_or_drops_varying_predictor(self):
        fields = [("left", "m"), ("angle", "degrees"), ("rate", "Hz"), ("height", "cm")]
        self.record.update(num_instances=12, num_features=3, index_col=None, target_col=["height"],
                           variables=[{"role": "Target" if name == "height" else "Feature", "name": name,
                                       "units": unit, "type": "Integer"} for name, unit in fields])
        responses = self.responses()
        responses[-1] = ("left,angle,rate,height\n" + "".join(
            f"{i},2,{rate},{i+rate}\n" for i in range(6) for rate in [1, 2])).encode()
        objective = ("Estimate tidal height. Keep repeated configuration measurements together "
                     "when freezing the development split to avoid leakage.")
        for group_features, error in (((), "DATASET_GROUPING_UNRESOLVED"),
                                      (("angle", "unknown"), "DATASET_GROUPING_INCOMPATIBLE")):
            with patch("research.evaluation.public_catalog._read", side_effect=responses) as read:
                with self.assertRaises(Problem) as caught:
                    resolve_catalog(CatalogRequest(objective, ("Tidal height",), group_features=group_features))
                self.assertEqual(caught.exception.code, error)
                self.assertLess(read.call_count, 3)
        with patch("research.evaluation.public_catalog._read", side_effect=responses):
            table = resolve_catalog(CatalogRequest(objective, ("Tidal height",), group_features=("angle", "left")))
        data = json.loads(table.content)
        self.assertEqual(data["source"]["split"]["group_indices"], [0, 1])
        train, dev = data["features"]["training"], data["features"]["development"]
        self.assertFalse({tuple(r["features"][:2]) for r in train} & {tuple(r["features"][:2]) for r in dev})
        self.assertEqual({r["features"][2] for r in dev}, {1, 2})

    def test_typical_temporal_or_duplicate_checks_do_not_require_grouping_declaration(self):
        self.assertFalse(grouping_requested("Use chronological validation to prevent data leakage."))
        self.assertFalse(grouping_requested("Check repeated measurements and duplicate rows before training."))
        self.assertFalse(grouping_requested("Do not use a grouped split."))
        self.assertTrue(grouping_requested("Group by fixed equipment settings before splitting."))

    def test_metadata_constraints_and_tied_records_fail_closed(self):
        for kwargs in ({"target": "other"}, {"required_features": ("missing",)}):
            with patch("research.evaluation.public_catalog._read", side_effect=self.responses()) as read:
                with self.assertRaises(Problem) as caught:
                    resolve_catalog(CatalogRequest("Predict tidal height", ("Tidal height",), **kwargs))
                self.assertEqual(caught.exception.code, "CATALOG_MATCH_UNRESOLVED")
                self.assertEqual(read.call_count, 2)
        records = [{"id": i, "name": "Tidal Height"} for i in (42, 43)]
        other = self.record | {"uci_id": 43, "data_url": ROOT + "/static/public/43/data.csv"}
        responses = [json.dumps({"data": records}), self.responses()[1], json.dumps({"data": other})]
        with patch("research.evaluation.public_catalog._read", side_effect=responses):
            with self.assertRaises(Problem) as caught:
                resolve_catalog(CatalogRequest("Predict tidal height", ("Tidal height",)))
            self.assertEqual(caught.exception.code, "CATALOG_MATCH_UNRESOLVED")

    def test_invalid_row_identity_missing_observations_and_changed_bytes(self):
        request = CatalogRequest("Predict tidal height", ("Tidal height",))
        for old, new in ((b"102", b"101"), (b"1,2", b"1,"), (b"2,3", b"2,nan")):
            responses = self.responses()
            responses[-1] = responses[-1].replace(old, new)
            with patch("research.evaluation.public_catalog._read", side_effect=responses):
                with self.assertRaises(Problem):
                    resolve_catalog(request)
        self.record["sha256"] = "0" * 64
        with patch("research.evaluation.public_catalog._read", side_effect=self.responses()):
            with self.assertRaises(Problem) as caught:
                resolve_catalog(request)
            self.assertEqual(caught.exception.code, "CATALOG_CHECKSUM_MISMATCH")
