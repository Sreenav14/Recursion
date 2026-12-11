from io import BytesIO
import unittest
from zipfile import ZipFile

from benchmarks.bounded_movielens import DEV_END, TRAIN_END
from benchmarks.movielens_capacity import (
    Tier,
    audit_tier,
    check_development_coverage,
    freeze_training,
    read_train_and_development,
)


class CapacityAuditTests(unittest.TestCase):
    def setUp(self):
        # Catalog is warm; no qualifying user can enter except 1 and 2.
        self.train = [
            (1, i, 4, TRAIN_END - 2) for i in range(1, 6)
        ] + [(2, i, 4, TRAIN_END - 1) for i in range(6, 11)
        ] + [(10 + i, i, 4, TRAIN_END - 3) for i in range(11, 71)]
        self.tier = Tier("test", 1, 70, 5)

    def test_cohort_is_frozen_before_reading_development(self):
        frozen = freeze_training(self.train, self.tier)
        self.assertEqual(frozen["users"], [2])
        self.assertEqual(frozen["pairs"], [(2, i) for i in range(6, 11)])
        first = audit_tier(self.train, [(2, 20, 4, TRAIN_END)], self.tier)
        later = audit_tier(self.train, [(1, 20, 4, TRAIN_END)], self.tier)
        self.assertEqual(first["training_scope_sha256"], later["training_scope_sha256"])
        self.assertEqual(first["scorable_development_queries"], 1)
        self.assertEqual(later["scorable_development_queries"], 0)
        self.assertEqual(first["min_eligible_items"], 65)

    def test_exclusions_are_disjoint(self):
        coverage = check_development_coverage(freeze_training(self.train, self.tier), [
            (2, 20, 4, TRAIN_END), (2, 20, 5, TRAIN_END + 1),
            (2, 21, 3, TRAIN_END), (2, 6, 4, TRAIN_END),
            (2, 80, 4, TRAIN_END), (1, 20, 4, TRAIN_END),
            (21, 20, 4, TRAIN_END), (999, 20, 4, TRAIN_END),
        ])
        self.assertEqual(set(coverage["scorable_users"]), {2})
        self.assertEqual(coverage["development_positive_pairs"], 6)
        self.assertEqual(coverage["exclusion_counts"], {
            "no_train_user": 1, "warm_user_not_viable": 1, "viable_user_over_cap": 1,
            "item_has_no_train_positive": 1, "warm_item_outside_catalog": 0,
            "already_seen_in_train": 1, "eligible": 1,
        })

    def test_late_rows_are_rejected_by_audit_and_not_parsed_from_archive(self):
        with self.assertRaises(ValueError):
            freeze_training(self.train + [(1, 20, 4, TRAIN_END)], self.tier)
        with self.assertRaises(ValueError):
            check_development_coverage(freeze_training(self.train, self.tier), [(2, 20, 4, DEV_END)])
        archive = BytesIO()
        with ZipFile(archive, "w") as handle:
            handle.writestr(
                "ml-100k/u.data",
                f"1\t2\t4\t{TRAIN_END - 1}\n1\t3\t5\t{TRAIN_END}\n"
                f"LATE_IDS_AND_RATING_MUST_NOT_BE_PARSED\t{DEV_END}\n",
            )
        self.assertEqual(read_train_and_development(archive), (
            [(1, 2, 4, TRAIN_END - 1)], [(1, 3, 5, TRAIN_END)]
        ))

