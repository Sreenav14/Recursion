"""Evidence ranking regressions using local, synthetic text only."""
from unittest import TestCase
from unittest.mock import patch

from research.knowledge.public_references import _html_passages, _passage, collect_public_references


class PublicPassageRankingTests(TestCase):
    def test_discovery_follows_relevant_non_latin_link_on_approved_host_only(self):
        topic = "\u03c4\u03c1\u03bf\u03c7\u03b9\u03b1"
        root = "https://papers.example/"
        article = root + "article"
        def fetch(url, hosts, *, objective):
            if url == root:
                return "Index", [("https://other.example/article", topic),
                                 ("/other", "Unrelated"), ("/article", topic.upper())]
            self.assertEqual(url, article)
            return "Relevant orbital observations", []
        with patch("research.knowledge.public_references._fetch", side_effect=fetch) as transport:
            sources, issues = collect_public_references([], {"papers.example"}, objective=topic, read_limit=2)
        self.assertEqual(issues, [])
        self.assertEqual([c.args[0] for c in transport.call_args_list], [root, article])
        self.assertEqual(sources[-1]["url"], article)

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

    def test_unicode_fallback_finds_a_contiguous_late_topic(self):
        filler = " neutral prose " * 200
        quote = "Η θερμική αγωγιμότητα μειώθηκε."
        source = f"{filler}{quote}{filler}"
        selected = _passage(source, "θερμική αγωγιμότητα")
        self.assertIn(quote, selected)
        self.assertIn(selected, " ".join(source.split()))
        self.assertLessEqual(len(selected), 2200)

    def test_unicode_pdf_selects_the_relevant_page_not_first_page(self):
        from hashlib import sha256
        from urllib.parse import urlsplit
        from unittest.mock import MagicMock

        url = "https://papers.example/reference.pdf"
        body = b"%PDF-mocked-authorized-fixture"
        quote = "Η θερμική αγωγιμότητα μειώθηκε."
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/pdf"
        response.getheader.return_value = "identity"
        response.read.return_value = body
        with (patch("research.knowledge.public_references._approved_connection",
                    return_value=(urlsplit(url), connection)),
              patch("research.knowledge.pdf_text.configured_pdf_extractor", return_value=object()),
              patch("research.knowledge.pdf_text.extract_pdf_text", return_value=["Άλλα αποτελέσματα.", quote])):
            sources, issues = collect_public_references(
                [url], {"papers.example"}, objective="θερμική αγωγιμότητα", read_limit=1, follow_links=False)
        self.assertEqual(issues, [])
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["page_number"], 2)
        self.assertEqual(sources[0]["excerpt"], quote)
        self.assertEqual(sources[0]["document_sha256"], sha256(body).hexdigest())
