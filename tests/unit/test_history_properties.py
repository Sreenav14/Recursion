"""Bounded exhaustive checks on real decision and comparator code."""
from copy import deepcopy
from itertools import permutations, product
from math import nextafter
from unittest import TestCase

from research.api.objective_report import _decision, objective_summary
from research.evaluation.symbolic_identity import verify_polynomial_identity
from research.kernel.research_contracts import ResearchExperimentHistory
from research.evaluation.baseline_intent import generated_reference_intent
from research.evaluation.reference_manifests import SEASONAL_LAG, _ALLOWED_PERIOD_MAX
from tests.context_audit.probes import row


class HistoryProperties(TestCase):
    def test_two_round_score_order_and_evidence_state_never_infer_selection(self):
        """Every score ordering at a fixed baseline has the same authority limit."""
        for ranking in (False, True):
            domain = (0., .125, .25, .5, 1.) if ranking else (0., 2., 5., 7., 10.)
            baseline = domain[2]
            for scores in product(domain, repeat=2):
                for states in product(("verified", "failed", "same_receipt"), repeat=2):
                    rows = []
                    for i, (score, state) in enumerate(zip(scores, states), 1):
                        record = row(i, rank=ranking, candidate_score=score, candidate_minus_baseline=score-baseline)
                        if state == "failed":
                            record.update(status="failed", numeric_result=None)
                        elif state == "same_receipt":
                            record["numeric_result"]["candidate_receipt_sha256"] = "e" * 64
                        rows.append(record)
                    for order in permutations(rows):
                        summary = _decision({}, {"iterations": list(order)})
                        self.assertEqual(summary["iteration"], 2)
                        self.assertNotIn("retained_development_result", summary)
                        self.assertNotIn("selection", summary)
                        previous = summary.get("previous_development_result")
                        self.assertEqual(previous and previous["comparison"]["candidate"],
                                         scores[0] if states[0] == "verified" else None)
                        latest = summary.get("comparison")
                        self.assertEqual(latest and latest["candidate"], scores[1] if states[1] == "verified" else None)

    def test_duplicate_iteration_is_ambiguous_in_either_order(self):
        for rows in permutations([row(1), row(1, -1)]):
            history = {"iterations": list(rows)}
            with self.assertRaisesRegex(ValueError, "unique"):
                ResearchExperimentHistory.model_validate(history)
            result = objective_summary({}, history)
            self.assertEqual(result["status"], "unverified")
            self.assertNotIn("comparison", result)
            self.assertNotIn("retained_development_result", result)

    def test_rounded_gains_preserve_exact_observations_without_cross_round_ranking(self):
        baseline = 1e12
        worse = nextafter(0., 1.)
        self.assertEqual(baseline - worse, baseline)
        for order in permutations([row(1, baseline_score=baseline, candidate_score=worse,
                                       candidate_minus_baseline=-baseline),
                                   row(2, baseline_score=baseline, candidate_score=0.,
                                       candidate_minus_baseline=-baseline)]):
            result = _decision({}, {"iterations": list(order)})
            self.assertEqual(result["comparison"]["candidate"], 0.)
            self.assertEqual(result["previous_development_result"]["comparison"]["candidate"], worse)
            self.assertNotIn("retained_development_result", result)

    def test_delta_sign_at_adjacent_floats(self):
        for rank, baseline in [(True, 0.5), (False, 1.), (False, 1e12)]:
            for candidate in (nextafter(baseline, 0.), baseline, nextafter(baseline, 2e12)):
                gap = nextafter(baseline, 2e12) - baseline
                for delta in {0., gap, -gap, candidate - baseline}:
                    record = row(1, rank=rank, baseline_score=baseline, candidate_score=candidate,
                                 candidate_minus_baseline=delta)
                    decision = _decision({}, {"iterations": [record]})
                    sign_matches = (delta > 0) == (candidate > baseline) and (delta < 0) == (candidate < baseline)
                    self.assertEqual("comparison" in decision, sign_matches)

    def test_tampering_with_any_polynomial_receipt_field_invalidates_the_check(self):
        for a, b in product(range(-3, 4), repeat=2):
            left = f"({a}*x+({b}))**2"
            right = f"{a*a}*x*x+({2*a*b})*x+{b*b}"
            receipt = verify_polynomial_identity(left, right)
            self.assertEqual(receipt["status"], "verified_identity")
            self.assertEqual(verify_polynomial_identity(left, right + "+1")["status"], "nonidentity")
            for field in receipt:
                changed = receipt | {field: "changed"}
                summary = objective_summary({"citation_audit": [{"symbolic_identity": changed}]}, None)
                self.assertEqual(summary["symbolic_checks"][0]["status"], "unverified_receipt", field)

    def test_unmatched_quotes_never_turn_into_verified_sources(self):
        for flags in product((True, False), repeat=8):
            matched, retained_flags = flags[:4], flags[4:]
            quotes = [f"Primary measured result for cohort {i} was conclusive." for i in range(4)]
            evidence = [{"id": str(i), "excerpt": f"Results: {quotes[i]} Limitations follow."}
                        for i, exists in enumerate(retained_flags) if exists]
            claims = [{"quote_matched": value, "evidence_id": str(i), "quote": quotes[i]}
                      for i, value in enumerate(matched)]
            result = objective_summary({"citation_audit": [{"claims": claims}],
                                        "specialists": [{"evidence": evidence}]}, None)
            self.assertEqual(set(result.get("unverified_source_ids", [])),
                             {str(i) for i, value in enumerate(matched) if not (value and retained_flags[i])})
            self.assertNotIn("comparison", result)

    def test_stale_quote_flags_cannot_bypass_current_exact_excerpt(self):
        from research.api.objective_report import revalidate_citation_audit

        quote = "The primary measured result was not conclusive."
        evidence = [{"id": "changed", "excerpt": "The primary measured result was conclusive."},
                    {"id": "correct", "excerpt": quote},
                    {"id": "missing-excerpt"},
                    {"id": "short", "excerpt": "Short text only."}]
        claims = [
            {"evidence_id": "changed", "quote_matched": True, "quote": quote},
            {"evidence_id": "missing-excerpt", "quote_matched": True, "quote": quote},
            {"evidence_id": "correct", "quote_matched": True},
            {"evidence_id": "short", "quote_matched": True, "quote": "Short text"},
            {"evidence_id": "correct", "quote_matched": False, "quote": quote},
            {"evidence_id": "correct", "quote_matched": True, "quote": quote.replace(" ", "  ")},
        ]
        study = {"citation_audit": [{"claims": claims, "matching_quotes": 5, "unverified_citations": 1}],
                 "specialists": [{"evidence": evidence}]}
        projected = revalidate_citation_audit(study)["citation_audit"][0]
        self.assertEqual([claim["quote_matched"] for claim in projected["claims"]],
                         [False, False, False, False, False, True])
        self.assertEqual((projected["matching_quotes"], projected["unverified_citations"]), (1, 5))
        self.assertEqual(study["citation_audit"][0]["matching_quotes"], 5)
        self.assertTrue(claims[0]["quote_matched"])

    def test_quote_revalidation_rejects_changed_receipt_bytes_even_when_quote_still_matches(self):
        from hashlib import sha256

        quote = "The observed result was limited to the tested setting."
        digest = sha256(quote.encode()).hexdigest()
        claim = {"evidence_id": "receipt", "quote": quote, "quote_matched": True}
        source = {"id": "receipt", "excerpt": quote, "excerpt_sha256": digest}
        for excerpt, expected in ((quote, []), (f"{quote} Altered continuation.", ["receipt"])):
            with self.subTest(excerpt=excerpt):
                result = objective_summary({
                    "citation_audit": [{"claims": [claim]}],
                    "collected_public_sources": [source | {"excerpt": excerpt}],
                }, None)
                self.assertEqual(result.get("unverified_source_ids", []), expected)

    def test_replay_oracle(self):
        prior = row(1, 2)
        latest = row(2) | {"status": "queued", "numeric_result": None}
        rows = [latest, prior]
        original = deepcopy(rows)
        initial = _decision({}, {"iterations": rows})
        self.assertEqual(initial, _decision({}, {"iterations": list(reversed(rows))}))
        self.assertEqual(rows, original)
        self.assertEqual(initial["previous_development_result"]["candidate_version_sha256"], prior["candidate_version_sha256"])
        self.assertNotIn("retained_development_result", initial)

    def test_permutation_and_failures_preserve_chronologically_previous_observation(self):
        for changes in product((None, -1, 0, 1, 2), repeat=3):
            records = [row(i, value or 0) if value is not None else
                       row(i) | {"status": "failed", "numeric_result": None}
                       for i, value in enumerate(changes, 1)]
            previous_iteration = 2 if changes[1] is not None else 1 if changes[0] is not None else None
            for order in permutations(records):
                summary = _decision({}, {"iterations": list(order)})
                previous = summary.get("previous_development_result")
                self.assertEqual(previous and previous["iteration"], previous_iteration, changes)
                self.assertNotIn("retained_development_result", summary)

    def test_all_three_digit_seasonal_periods(self):
        for period in range(1001):
            result = generated_reference_intent(f"Compare against {period}-month seasonal lag.", ranking=False)
            self.assertEqual(result, (SEASONAL_LAG, period) if 1 <= period <= _ALLOWED_PERIOD_MAX else None, period)

