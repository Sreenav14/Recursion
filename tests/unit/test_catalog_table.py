import hashlib
import json

import unittest

from research.evaluation.catalog_table import prepare_table
from research.evaluation.development_inputs import prepare_development_inputs


SOURCE = {"origin": "public_web", "reference": "https://example.org/data.csv",
          "license": "CC0-1.0", "source_sha256": "a" * 64}


def table():
    return ["x", "y", "target"], [[i, i % 2, i * 2] for i in range(15)]


class CatalogTableTests(unittest.TestCase):
  def test_prepares_reproducible_valid_scalar_input_and_separates_labels(self):
    headers, rows = table()
    first = prepare_table(headers, rows, target="target", features=["x", "y"], source=SOURCE)
    second = prepare_table(headers, rows, target="target", features=["x", "y"], source=SOURCE)
    self.assertEqual(first, second)
    validated = prepare_development_inputs(first, source_sha256=hashlib.sha256(first).hexdigest())
    feature_data = json.loads(validated.features)
    self.assertTrue(feature_data["training"] and feature_data["development"])
    self.assertTrue(all("target" not in row for row in feature_data["development"]))
    self.assertEqual(len(json.loads(validated.development_cases)), len(feature_data["development"]))


  def test_identical_feature_vectors_never_cross_partitions(self):
    headers, rows = table()
    rows += [[rows[0][0], rows[0][1], 999]]
    raw = prepare_table(headers, rows, target="target", features=["x", "y"], source=SOURCE)
    feature_data = json.loads(prepare_development_inputs(raw, source_sha256=hashlib.sha256(raw).hexdigest()).features)
    train = {tuple(row["features"]) for row in feature_data["training"]}
    dev = {tuple(row["features"]) for row in feature_data["development"]}
    self.assertFalse(train & dev)


  def test_rejects_invalid_or_truncated_rows(self):
    for bad in ([[0, 0]], [[0, 0, float("nan")]], [[0, 0, 1, 2]]):
      with self.subTest(row=bad), self.assertRaises(ValueError):
        prepare_table(["x", "y", "target"], bad, target="target", features=["x", "y"], source=SOURCE)

  def test_accepts_csv_numeric_strings(self):
    headers = ["x", "target"]
    rows = [[str(i), str(i * 2)] for i in range(12)]
    raw = prepare_table(headers, rows, target="target", features=["x"], source=SOURCE)
    self.assertTrue(prepare_development_inputs(raw, source_sha256=hashlib.sha256(raw).hexdigest()).sample_count)

  def test_reserves_distinct_groups_and_seals_labels(self):
    rows = [[i, t, 1000+i+t] for i in range(20) for t in [3, 7, 14]]
    def prepare(items):
      return prepare_table(["mass", "time", "result"], items, target="result",
                           features=["mass", "time"], source=SOURCE,
                           group_features=["mass"], units={"mass":"kg", "time":"days"}, reserve_final=True)
    raw = prepare(rows)
    self.assertEqual(raw, prepare(reversed(rows)))
    data = json.loads(raw)
    split = data["source"]["split"]
    self.assertEqual(split["counts"], [36, 12, 12])
    self.assertEqual(split["group_counts"], [12, 4, 4])
    train, dev = [{row["features"][0] for row in data["features"][k]} for k in ["training","development"]]
    self.assertFalse(train & dev)
    self.assertEqual(len(train | dev), 16)
    self.assertEqual({row["features"][1] for row in data["features"]["development"]}, {3, 7, 14})
    changed = json.loads(prepare([[i, t, y if i in train | dev else y+1] for i,t,y in rows]))
    self.assertEqual(data["features"], changed["features"])
    self.assertEqual(data["development_cases"], changed["development_cases"])
    self.assertNotEqual(split["final_sha256"], changed["source"]["split"]["final_sha256"])
    split["group_indices"] = [1]
    raw = json.dumps(data).encode()
    with self.assertRaises(ValueError):
      prepare_development_inputs(raw, source_sha256=hashlib.sha256(raw).hexdigest())

  def test_group_ties_do_not_encode_label_rank(self):
    headers, rows = table()
    records = [[x, y, label] for x, y, _ in rows for label in [8, 1]]
    data = json.loads(prepare_table(headers, records, target="target", features=["x", "y"],
                                    source=SOURCE, reserve_final=True))
    self.assertEqual([c["target"] for c in data["development_cases"]], [8, 1]*3)
