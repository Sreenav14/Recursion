import asyncio
from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.api.durable_content import reference_ids
from research.api.reference_library import after_investigation, documents, register, content_bytes
from research.kernel import Problem, Scope
from research.knowledge.opensearch import OpenSearchKnowledgeIndex


def sample():
    excerpt = "An explanation of PostgreSQL write-ahead logging."
    digest = sha256(excerpt.encode()).hexdigest()
    return dict(url="https://www.postgresql.org/docs/current/wal-intro.html", name="www.postgresql.org",
                excerpt=excerpt, excerpt_sha256=digest, id="public:" + digest, retrieved_at="2026-12-11T00:00:00Z")


def completed(*items):
    receipt = dict(review_kind="live_objective_study", save_public_references=True,
                   collected_public_sources=list(items))
    return SimpleNamespace(control_state="running", investigation=SimpleNamespace(status="succeeded", evidence=receipt))


class ReferenceLibraryTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.catalog = Mock()
        self.catalog.content.upload.return_value.id = uuid4()
        self.catalog.content.freeze.return_value.id = uuid4()
        self.catalog.queue_knowledge_build.return_value = {"status": "queued"}
        self.args = (self.catalog, self.scope, object(), Mock(), OpenSearchKnowledgeIndex(None))

    def test_validates_entire_batch_before_writing(self):
        for bad in ({"excerpt": "tampered"}, {"id": "invented"}, {"url": "https://other.invalid/"},
                    {"retrieved_at": None}, {"url": "http://www.postgresql.org/"}):
            with self.assertRaises(Problem):
                register(completed(sample(), sample() | bad), *self.args)
        self.catalog.content.upload.assert_not_called()

    def test_corrupt_receipts_return_stable_conflict_before_storage(self):
        baseline = sample()
        scenarios = (
            [baseline, None],
            [baseline, {}],
            [baseline | {"excerpt": []}],
            [baseline | {"retrieved_at": 4}],
            [baseline | {"url": "https://www.postgresql.org:bad/docs"}],
            [baseline | {"url": "https://www.postgresql.org:99999/docs"}],
            [baseline | {"url": "https://[www.postgresql.org/docs"}],
            {"url": baseline["url"]},
            [baseline] * 4,
        )
        for rows in scenarios:
            with self.subTest(rows=rows):
                run = completed(baseline)
                run.investigation.evidence["collected_public_sources"] = rows
                with self.assertRaises(Problem) as raised:
                    register(run, *self.args)
                self.assertEqual((raised.exception.status, raised.exception.code), (409, "INVALID_REFERENCE"))
        self.catalog.content.upload.assert_not_called()
        self.catalog.content.freeze.assert_not_called()
        self.catalog.queue_knowledge_build.assert_not_called()

    def test_no_promotion_without_consent_or_on_cancellation_or_hosted_index(self):
        run = completed(sample())
        run.investigation.evidence.pop("save_public_references")
        with self.assertRaises(Problem):
            register(run, *self.args)
        run = completed(sample())
        run.control_state = "cancelled"
        with self.assertRaises(Problem):
            documents(run)
        hosted = SimpleNamespace(settings={"embedding_model": "paid"}, local_embedding=False)
        with self.assertRaises(Problem):
            register(completed(sample()), *self.args[:-1], hosted)
        self.catalog.content.upload.assert_not_called()

    def test_scope_versioning_and_replay(self):
        item = sample()
        content = content_bytes(item["url"], item["excerpt"])
        digest = sha256(content).hexdigest()
        original = reference_ids(self.scope, item["url"], digest)
        self.assertEqual(original, reference_ids(self.scope, item["url"], digest))
        changed = reference_ids(self.scope, item["url"], "a" * 64)
        self.assertEqual(original[0], changed[0])
        self.assertNotEqual(original[1], changed[1])
        other = Scope.parse(self.scope.workspace_id, uuid4())
        self.assertNotEqual(original, reference_ids(other, item["url"], digest))
        result = register(completed(item, item), *self.args)
        self.assertEqual(result["status"], "queued")
        self.catalog.content.upload.assert_called_once()
        self.assertEqual(self.catalog.content.upload.call_args.args[3], content)
        key = self.catalog.content.freeze.call_args.args[4]
        self.catalog.queue_knowledge_build.return_value = {"status": "ready"}
        self.assertEqual(register(completed(item), *self.args)["status"], "ready")
        self.assertEqual(self.catalog.content.freeze.call_args.args[4], key)

    def test_same_url_passages_form_one_canonical_document_without_changing_single_receipts(self):
        first = sample()
        excerpt = "A separate verified excerpt from a later section."
        digest = sha256(excerpt.encode()).hexdigest()
        second = first | {"excerpt": excerpt, "excerpt_sha256": digest, "id": f"public:{digest}"}
        url = first["url"]
        bundle = documents(completed(first, second, first))
        self.assertEqual(bundle, documents(completed(second, first)))
        self.assertEqual(list(bundle), [url])
        self.assertIn(first["excerpt"].encode(), bundle[url])
        self.assertIn(second["excerpt"].encode(), bundle[url])
        self.assertIn(digest.encode(), bundle[url])
        self.assertEqual(documents(completed(first))[url], content_bytes(url, first["excerpt"]))
        with self.assertRaises(Problem):
            register(completed(first, second | {"excerpt": "tampered"}), *self.args)
        self.catalog.content.upload.assert_not_called()
        too_long = "x" * 2200
        bad_digest = sha256(too_long.encode()).hexdigest()
        with self.assertRaises(Problem):
            register(completed(first, second | {"excerpt": too_long, "excerpt_sha256": bad_digest,
                                                "id": f"public:{bad_digest}"}), *self.args)
        self.catalog.content.upload.assert_not_called()
        register(completed(first, second), *self.args)
        self.catalog.content.upload.assert_called_once()
        self.assertEqual(self.catalog.content.upload.call_args.args[3], bundle[url])
        self.assertEqual(self.catalog.content.upload.call_args.kwargs["reference_url"], url)
        first_key = self.catalog.content.freeze.call_args.args[4]
        register(completed(second, first), *self.args)
        self.assertEqual(self.catalog.content.freeze.call_args.args[4], first_key)

    def test_scholarly_and_pdf_provenance_is_retained_without_weakening_validation(self):
        abstract = sample() | {"source_kind": "publisher_deposited_abstract",
            "name": "A scientific paper", "doi": "10.1234/paper",
            "url": "https://api.crossref.org/works/10.1234/paper"}
        pdf = sample() | {"source_kind": "pdf_extracted_passage",
            "document_sha256": "d"*64, "page_number": 2, "extracted_pages": 7}
        register(completed(abstract, pdf), *self.args)
        stored = [call.args[3] for call in self.catalog.content.upload.call_args_list]
        self.assertTrue(any(b"Publisher-deposited abstract; DOI: 10.1234/paper" in content for content in stored))
        self.assertTrue(any(b"PDF page 2 of 7" in content for content in stored))
        for bad in (abstract | {"doi": "10.1234/other"}, pdf | {"page_number": 8},
                    pdf | {"document_sha256": "invalid"}):
            with self.assertRaises(Problem):
                documents(completed(bad))

    def test_completion_triggers_registration_without_browser_and_empty_run_skips(self):
        self.assertEqual(register(completed(), *self.args), {"status": "empty"})
        pending = completed()
        pending.investigation.status = "running"
        self.catalog.research_runs.read.side_effect = [pending, completed(sample())]
        with patch("research.api.reference_library.asyncio.sleep"):
            asyncio.run(after_investigation(*self.args[:3], uuid4(), *self.args[3:]))
        self.catalog.queue_knowledge_build.assert_called_once()
