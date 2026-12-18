from unittest import TestCase

from research.evaluation.catalog_ranking import rank_candidates


class CatalogRankingTests(TestCase):
    def test_normalizes_dashes_and_plurals_and_ranks_title_evidence_first(self):
        exact = {"id": "a", "title": "Urban-Tree Inventories", "description": ""}
        weak = {"id": "b", "title": "Urban records", "description": "tree inventory"}
        unrelated = {"id": "c", "title": "Ocean temperatures"}
        self.assertEqual(rank_candidates("urban tree inventory", [weak, unrelated, exact]), [exact, weak])

    def test_generic_terms_do_not_create_matches(self):
        candidates = [{"id": "a", "title": "Regression dataset"},
                      {"id": "b", "title": "Dataset for regression benchmarks"}]
        self.assertEqual(rank_candidates("regression dataset", candidates), [])

    def test_description_can_retrieve_and_irrelevant_entries_are_filtered(self):
        relevant = {"id": "a", "title": "Collection A", "description": "monthly rainfall measurements"}
        unrelated = {"id": "b", "title": "Collection B", "description": "daily temperature values"}
        self.assertEqual(rank_candidates("rainfall", [unrelated, relevant]), [relevant])

    def test_equal_evidence_keeps_catalog_order_and_original_objects(self):
        first = {"id": "first", "title": "Signal readings"}
        second = {"id": "second", "title": "Signal readings"}
        result = rank_candidates("signal", [first, second])
        self.assertEqual(result, [first, second])
        self.assertIs(result[0], first)

    def test_empty_and_generic_queries_return_no_results(self):
        entry = {"id": "a", "title": "Anything"}
        self.assertEqual(rank_candidates("", [entry]), [])
        self.assertEqual(rank_candidates("the and dataset", [entry]), [])
