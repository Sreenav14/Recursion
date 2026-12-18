"""Evidence ranking regressions using local, synthetic text only."""
from unittest import TestCase

from research.knowledge.public_references import _html_passages


class PublicPassageRankingTests(TestCase):
    def test_coherent_topic_outranks_scattered_words_without_changing_source(self):
        filler = " neutral prose " * 100
        decoy = "Thermal in another context, conductivity in a list, and variability without a finding."
        direct = "Thermal conductivity decreases in the treated sample."
        other = "Particle distribution was stable."
        source = f"{filler}{decoy}{filler * 2}{direct}{filler * 2}{other}{filler}"
        passages = _html_passages(source, "", ("thermal conductivity variability", "particle distribution"))
        self.assertEqual(len(passages), 2)
        self.assertIn(direct, passages[0])
        self.assertNotIn(decoy, passages[0])
        self.assertIn(other, passages[1])
        self.assertLessEqual(sum(map(len, passages)), 2200)
        for passage in passages:
            self.assertIn(passage, " ".join(source.split()))
