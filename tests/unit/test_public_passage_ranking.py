"""Evidence ranking regressions using local, synthetic text only."""
from unittest import TestCase
from unittest.mock import patch

from research.knowledge.public_references import _html_passages, collect_public_references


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

    def test_weak_supplemental_passage_cannot_displace_stronger_other_page_excerpt(self):
        urls = ["https://papers.example/first", "https://papers.example/second"]
        filler = " neutral prose " * 100
        weak = "Conductivity appears here as an indexing label."
        strong = "Thermal conductivity fell after treatment."
        first = f"{filler}Particle distribution remained stable.{filler * 2}{weak}{filler}"
        second = f"{filler}Particle distribution varied across groups.{filler * 2}{strong}{filler}"
        bodies = dict(zip(urls, (first, second), strict=True))

        def fetch(url, hosts, *, objective, passage_goals):
            self.assertIn("papers.example", hosts)
            return _html_passages(bodies[url], objective, passage_goals), []

        with patch("research.knowledge.public_references._fetch", side_effect=fetch) as transport:
            sources, issues = collect_public_references(
                urls, {"papers.example"}, read_limit=2, follow_links=False,
                passage_goals=("particle distribution", "thermal conductivity"),
            )
        self.assertEqual(transport.call_count, 2)
        self.assertEqual(issues, [])
        self.assertEqual([source["url"] for source in sources], [urls[0], urls[1], urls[1]])
        self.assertIn("Particle distribution remained stable.", sources[0]["excerpt"])
        self.assertIn("Particle distribution varied across groups.", sources[1]["excerpt"])
        self.assertIn(strong, sources[2]["excerpt"])
        self.assertNotIn(weak, " ".join(source["excerpt"] for source in sources))
        for url in urls:
            self.assertLessEqual(sum(len(source["excerpt"]) for source in sources if source["url"] == url), 2200)

    def test_explicit_distinct_topics_work_for_unicode_source_text(self):
        filler = " neutral prose " * 100
        first = "Η θερμική αγωγιμότητα μειώθηκε."
        second = "Η κατανομή σωματιδίων παρέμεινε σταθερή."
        source = f"{filler}{first}{filler * 2}{second}{filler}"
        passages = _html_passages(source, "Review evidence", ("θερμική αγωγιμότητα", "κατανομή σωματιδίων"))
        self.assertEqual(len(passages), 2)
        self.assertIn(first, passages[0])
        self.assertIn(second, passages[1])
        self.assertLessEqual(sum(map(len, passages)), 2200)
        self.assertTrue(all(passage in " ".join(source.split()) for passage in passages))
