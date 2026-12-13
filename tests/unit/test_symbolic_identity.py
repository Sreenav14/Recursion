from unittest import TestCase

from research.evaluation.symbolic_identity import verify_polynomial_identity
from research.orchestration.objective_research import CandidateApproach, audit_approach


class SymbolicIdentityTests(TestCase):
    def test_multivariate_and_rational_identities(self):
        for left, right in (("(x+y)**2", "x*x+2*x*y+y*y"),
                            ("n*(n+1)/2", "(n*n+n)/2"),
                            ("(x-x)*y", "0"), ("(x/3)*3", "x")):
            with self.subTest(left=left, right=right):
                receipt = verify_polynomial_identity(left, right)
                self.assertEqual(receipt["status"], "verified_identity")
                self.assertEqual(receipt["left_sha256"], receipt["right_sha256"])
                self.assertEqual(receipt, verify_polynomial_identity(left, right))

    def test_nonidentities_and_unsupported_operations(self):
        self.assertEqual(verify_polynomial_identity("(x+y)**2", "x*x+y*y")["status"], "nonidentity")
        for expression in ("x/x", "1/0", "sin(x)", "x.__class__", "__import__('os')",
                           "x**1000000", "x**-1", "1.1*x", "(a+b+c+d+e+f+g+h)**12", "[x]"):
            with self.subTest(expression=expression):
                self.assertEqual(verify_polynomial_identity(expression, "1")["status"], "unsupported")

    def test_specialist_audit_does_not_promote_identity_to_experiment(self):
        approach = CandidateApproach(title="Expansion", hypothesis="Expand the polynomial.",
            proposed_test="Compare coefficients.", claims=[],
            symbolic_identity={"left": "(x+1)**2", "right": "x**2+2*x+1"})
        receipt = audit_approach(approach, [])
        self.assertEqual(receipt["symbolic_identity"]["status"], "verified_identity")
        self.assertFalse(receipt["experiment_executed"])
        self.assertEqual(receipt["matching_quotes"], 0)
