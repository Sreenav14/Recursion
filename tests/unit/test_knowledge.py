import unittest
from uuid import UUID

from research.knowledge import (
    DIMENSION,
    Finding,
    FindingOutbox,
    FindingSource,
    HashEmbedder,
    JobQueue,
    KnowledgeIndex,
    KnowledgeRetrievalSettings,
    Scope,
    TestDoubleEmbedderError,
    chunk_spans,
    cosine,
    embedding_fingerprint,
    normalize_text,
    search_knowledge,
)
from research.knowledge.worker import (
    KNOWLEDGE_INDEX,
    SOURCE_INGEST,
    run_knowledge_worker,
)

WS = Scope(workspace_id=UUID(int=101), project_id=UUID(int=201))
OTHER_PROJECT = Scope(workspace_id=UUID(int=101), project_id=UUID(int=202))
OTHER_WORKSPACE = Scope(workspace_id=UUID(int=102), project_id=UUID(int=201))

EVIDENCE = (
    "# Retrieval notes\n\n"
    "Length normalization improves recall when documents have very different lengths.\n\n"
    "The chunk overlap setting controls how much text repeats between neighbouring chunks."
)
FILLER = "Cooking recipes for a quiet Sunday kitchen with basil, tomatoes and warm bread."


def cite(source_id="doc-evidence"):
    return FindingSource(source_id=source_id, source_version_id="sv-1",
                         chunk_id="chunk-1", locator="paragraph 1")


def build_index() -> KnowledgeIndex:
    index = KnowledgeIndex(test_corpus=True)
    index.ingest(WS, "doc-evidence", EVIDENCE)
    index.ingest(WS, "doc-filler", FILLER)
    return index


class ChunkingTests(unittest.TestCase):
    def test_offsets_roundtrip_and_determinism(self):
        text = normalize_text("Para one is here.\r\n\r\nPara two follows it.\n\nPara three ends.")
        spans = chunk_spans(text, chunk_size=30, chunk_overlap=5)
        self.assertEqual(spans, chunk_spans(text, chunk_size=30, chunk_overlap=5))
        self.assertTrue(spans)
        for start, end in spans:
            self.assertTrue(0 <= start < end <= len(text))
            self.assertTrue(text[start:end].strip())

    def test_long_paragraph_is_hard_split_with_overlap(self):
        text = " ".join(f"word{i}" for i in range(200))
        spans = chunk_spans(text, chunk_size=100, chunk_overlap=20)
        self.assertGreater(len(spans), 1)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], len(text))
        for (_, prev_end), (next_start, _) in zip(spans, spans[1:]):
            self.assertLess(next_start, prev_end)  # overlap

    def test_rejects_invalid_chunk_settings_and_empty_text(self):
        with self.assertRaises(ValueError):
            chunk_spans("text", chunk_size=10, chunk_overlap=10)
        with self.assertRaises(ValueError):
            chunk_spans("text", chunk_size=0)
        with self.assertRaises(ValueError):
            KnowledgeIndex().ingest(WS, "doc", "   ")
        with self.assertRaises(ValueError):
            Scope(workspace_id="", project_id="proj")


class EmbeddingTests(unittest.TestCase):
    def test_deterministic_fixed_dimension_and_self_similarity(self):
        embedder = HashEmbedder()
        first = embedder.embed("length normalization improves recall")
        self.assertEqual(first, embedder.embed("length normalization improves recall"))
        self.assertEqual(len(first), DIMENSION)
        self.assertAlmostEqual(cosine(first, first), 1.0)
        self.assertEqual(embedding_fingerprint(embedder, "abc"),
                         embedding_fingerprint(HashEmbedder(), "abc"))
        self.assertEqual(embedder.embed(""), tuple([0.0] * DIMENSION))

    def test_hash_embedder_is_labelled_test_double(self):
        self.assertTrue(HashEmbedder.test_double)
        self.assertTrue(KnowledgeIndex().embedder_is_test_double)
        self.assertFalse(KnowledgeIndex().test_corpus)
        self.assertTrue(KnowledgeIndex(test_corpus=True).test_corpus)


class IngestionVersionTests(unittest.TestCase):
    def test_reingest_unchanged_is_idempotent(self):
        index = KnowledgeIndex()
        first = index.ingest(WS, "doc", EVIDENCE)
        second = index.ingest(WS, "doc", EVIDENCE)
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.version_id, second.version_id)
        self.assertEqual(first.chunk_ids, second.chunk_ids)

    def test_changed_content_new_version_old_marked_stale(self):
        index = KnowledgeIndex()
        first = index.ingest(WS, "doc", "Zebra quixotic baseline wording only here.")
        second = index.ingest(WS, "doc", "Completely replaced content about photon gardens.")
        self.assertNotEqual(first.version_id, second.version_id)
        self.assertEqual(second.stale_version_id, first.version_id)
        self.assertEqual(index.version_status(first.version_id), "stale")
        self.assertEqual(index.version_status(second.version_id), "ready")

    def test_stale_version_content_is_not_retrieved(self):
        index = KnowledgeIndex(test_corpus=True)
        index.ingest(WS, "doc", "Zebra quixotic baseline wording only here.")
        index.ingest(WS, "doc", "Completely replaced content about photon gardens.")
        for mode in ("bm25", "vector", "hybrid"):
            hits = search_knowledge(index, WS, "zebra quixotic",
                                    KnowledgeRetrievalSettings(retrieval_mode=mode))
            self.assertEqual(hits, [], mode)
        hits = search_knowledge(index, WS, "photon gardens")
        self.assertEqual([hit.document_id for hit in hits], ["doc"])


class RetrievalTests(unittest.TestCase):
    def test_known_evidence_retrieved_in_all_modes(self):
        index = build_index()
        for mode in ("bm25", "vector", "hybrid"):
            hits = search_knowledge(index, WS, "length normalization recall",
                                    KnowledgeRetrievalSettings(retrieval_mode=mode))
            self.assertTrue(hits, mode)
            self.assertEqual(hits[0].document_id, "doc-evidence", mode)
            self.assertEqual(hits[0].kind, "source", mode)

    def test_ranking_and_fingerprint_determinism(self):
        first, second = build_index(), build_index()
        config = KnowledgeRetrievalSettings()
        first_hits = search_knowledge(first, WS, "chunk overlap setting", config)
        second_hits = search_knowledge(second, WS, "chunk overlap setting", config)
        self.assertEqual([hit.chunk_id for hit in first_hits],
                         [hit.chunk_id for hit in second_hits])
        self.assertEqual([hit.score for hit in first_hits],
                         [hit.score for hit in second_hits])
        self.assertEqual(first.fingerprint(WS), second.fingerprint(WS))
        self.assertEqual(config.fingerprint(), KnowledgeRetrievalSettings().fingerprint())
        self.assertNotEqual(config.fingerprint(),
                            KnowledgeRetrievalSettings(rrf_k=30).fingerprint())

    def test_top_k_limit_and_config_validation(self):
        index = build_index()
        hits = search_knowledge(index, WS, "the", KnowledgeRetrievalSettings(top_k=1))
        self.assertLessEqual(len(hits), 1)
        for kwargs in ({"retrieval_mode": "tfidf"}, {"top_k": 0},
                       {"rrf_k": 0}, {"retrieval_mode": "hybrid", "rrf_k": None}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                KnowledgeRetrievalSettings(**kwargs)

    def test_cross_project_and_cross_workspace_denied(self):
        index = build_index()
        for scope in (OTHER_PROJECT, OTHER_WORKSPACE):
            for mode in ("bm25", "vector", "hybrid"):
                hits = search_knowledge(index, scope, "length normalization recall",
                                        KnowledgeRetrievalSettings(retrieval_mode=mode))
                self.assertEqual(hits, [], (scope, mode))
        # Same text ingested under another scope stays invisible to WS queries
        # beyond WS's own copy: hit version IDs must belong to WS's ingest.
        index.ingest(OTHER_PROJECT, "doc-evidence", EVIDENCE)
        ws_versions = {hit.version_id for hit in
                       search_knowledge(index, WS, "length normalization recall")}
        other_versions = {hit.version_id for hit in
                          search_knowledge(index, OTHER_PROJECT, "length normalization recall")}
        self.assertTrue(ws_versions)
        self.assertTrue(other_versions)
        self.assertNotEqual(ws_versions, other_versions)


class RetrievalHonestyTests(unittest.TestCase):
    """The hash embedder is a labelled test double: vector/hybrid modes
    refuse it over a real corpus; BM25 is unaffected; test corpora and
    real embedders are unaffected."""

    def test_real_corpus_refuses_vector_and_hybrid_but_not_bm25(self):
        index = KnowledgeIndex()  # default double, real corpus
        index.ingest(WS, "doc-evidence", EVIDENCE)
        for mode in ("vector", "hybrid"):
            with self.subTest(mode=mode), self.assertRaises(TestDoubleEmbedderError):
                search_knowledge(index, WS, "length normalization recall",
                                 KnowledgeRetrievalSettings(retrieval_mode=mode))
        hits = search_knowledge(index, WS, "length normalization recall",
                                KnowledgeRetrievalSettings(retrieval_mode="bm25"))
        self.assertTrue(hits)
        self.assertEqual(hits[0].document_id, "doc-evidence")

    def test_refusal_surfaces_even_on_an_empty_real_corpus(self):
        index = KnowledgeIndex()
        with self.assertRaises(TestDoubleEmbedderError):
            search_knowledge(index, WS, "anything",
                             KnowledgeRetrievalSettings(retrieval_mode="vector"))

    def test_test_corpus_may_use_the_double_in_all_modes(self):
        index = build_index()
        for mode in ("vector", "hybrid"):
            hits = search_knowledge(index, WS, "length normalization recall",
                                    KnowledgeRetrievalSettings(retrieval_mode=mode))
            self.assertTrue(hits, mode)

    def test_real_embedder_on_a_real_corpus_is_allowed(self):
        class RealEmbedder(HashEmbedder):
            model_version = "real-embedder-v1"
            test_double = False
            dimension = 1536

        index = KnowledgeIndex(embedder=RealEmbedder())
        self.assertFalse(index.embedder_is_test_double)
        index.ingest(WS, "doc-evidence", EVIDENCE)
        hits = search_knowledge(index, WS, "length normalization recall",
                                KnowledgeRetrievalSettings(retrieval_mode="vector"))
        self.assertTrue(hits)

    def test_semantic_index_rejects_a_different_dimension(self):
        class WrongSizeEmbedder(HashEmbedder):
            test_double = False
            dimension = 768

        with self.assertRaisesRegex(ValueError, "1536-dimensional"):
            KnowledgeIndex(embedder=WrongSizeEmbedder())


class FindingTests(unittest.TestCase):
    def test_failed_experiment_finding_remains_searchable(self):
        index = build_index()
        outbox = FindingOutbox(index)
        outbox.record(WS, Finding(
            finding_id="f-1", run_ref="exp-042",
            summary="Length normalization hurt recall on short documents",
            kind="negative_result", evaluation_id="eval-042", sources=(cite(),)))
        self.assertEqual(outbox.pending_count, 1)
        # The finding is not searchable until the outbox is processed.
        before = search_knowledge(index, WS, "normalization hurt recall")
        self.assertTrue(all(hit.kind == "source" for hit in before))
        self.assertEqual(outbox.process(), 1)
        hits = search_knowledge(index, WS, "normalization hurt recall short documents")
        self.assertTrue(hits)
        self.assertEqual(hits[0].kind, "finding")
        self.assertEqual(hits[0].document_id, "finding:f-1")
        self.assertIn("exp-042", hits[0].text)
        self.assertIn("negative_result", hits[0].text)

    def test_verified_and_negative_kinds_require_evaluation_id(self):
        for kind in ("verified_result", "negative_result"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                Finding("f", "run", "summary", kind=kind, sources=(cite(),))
            with self.subTest(kind=kind, empty=True), self.assertRaises(ValueError):
                Finding("f", "run", "summary", kind=kind, sources=(cite(),),
                        evaluation_id="  ")
            finding = Finding("f", "run", "summary", kind=kind, sources=(cite(),),
                              evaluation_id="eval-1")
            self.assertEqual(finding.kind, kind)

    def test_observation_and_hypothesis_need_no_evaluation(self):
        for kind in ("observation", "hypothesis"):
            finding = Finding("f", "run", "summary", kind=kind, sources=(cite(),))
            self.assertIsNone(finding.evaluation_id)
            self.assertEqual(finding.status, "active")

    def test_finding_validation(self):
        with self.assertRaises(ValueError):  # unknown kind
            Finding("f", "run", "summary", kind="succeeded", sources=(cite(),))
        with self.assertRaises(ValueError):  # citations are required
            Finding("f", "run", "summary", kind="observation")
        with self.assertRaises(ValueError):  # empty summary
            Finding("f", "run", " ", kind="observation", sources=(cite(),))
        with self.assertRaises(ValueError):  # unknown lifecycle status
            Finding("f", "run", "summary", kind="observation", sources=(cite(),),
                    status="archived")
        with self.assertRaises(TypeError):  # the legacy field is gone, loudly
            Finding("f", "run", "summary", outcome="failed", sources=(cite(),))

    def test_citation_validation(self):
        with self.assertRaises(ValueError):
            FindingSource(source_id=" ")
        with self.assertRaises(ValueError):
            FindingSource(source_id="doc", excerpt_sha256="not-a-digest")
        source = FindingSource(source_id="doc", excerpt_sha256="a" * 64)
        self.assertEqual(source.excerpt_sha256, "a" * 64)

    def test_outbox_replay_idempotent_and_stale_revision_never_overwrites(self):
        index = KnowledgeIndex(test_corpus=True)
        outbox = FindingOutbox(index)
        finding = Finding("f-1", "exp-1", "Original finding wording",
                          kind="observation", sources=(cite(),))
        outbox.record(WS, finding)
        outbox.record(WS, finding)
        self.assertEqual(outbox.process(), 1)
        self.assertEqual(outbox.process(), 0)
        outbox.record(WS, Finding("f-1", "exp-2", "Updated finding wording",
                                  kind="observation", sources=(cite(),), revision=2))
        self.assertEqual(outbox.process(), 1)
        outbox.record(WS, finding)  # delayed replay of revision 1
        self.assertEqual(outbox.process(), 0)
        hits = search_knowledge(index, WS, "updated finding wording")
        self.assertEqual([hit.document_id for hit in hits], ["finding:f-1"])
        self.assertTrue(all(hit.version_id.endswith("@2") for hit in hits))
        self.assertEqual(search_knowledge(index, WS, "original",
                                          KnowledgeRetrievalSettings(retrieval_mode="bm25")), [])

    def test_outbox_key_is_type_aggregate_version_not_content(self):
        outbox = FindingOutbox(KnowledgeIndex())
        finding = Finding("f-1", "exp-1", "Wording one", kind="observation",
                          sources=(cite(),))
        first = outbox.record(WS, finding)
        again = outbox.record(WS, finding)
        self.assertEqual(first.event_id, again.event_id)
        self.assertEqual(outbox.pending_count, 1)
        # Same key, different content: the SQL UNIQUE conflict, loudly.
        changed = Finding("f-1", "exp-1", "Wording two", kind="observation",
                          sources=(cite(),))
        with self.assertRaises(ValueError):
            outbox.record(WS, changed)
        # A bumped revision is a new event under the same aggregate.
        bumped = outbox.record(WS, Finding("f-1", "exp-1", "Wording two",
                                           kind="observation", sources=(cite(),),
                                           revision=2))
        self.assertNotEqual(bumped.event_id, first.event_id)
        self.assertEqual(outbox.pending_count, 2)

    def test_outbox_rejects_legacy_records_loudly(self):
        outbox = FindingOutbox(KnowledgeIndex())
        with self.assertRaises(TypeError):
            outbox.record(WS, {"finding_id": "f", "outcome": "failed"})

    def test_findings_are_scoped(self):
        index = KnowledgeIndex(test_corpus=True)
        outbox = FindingOutbox(index)
        outbox.record(OTHER_PROJECT, Finding(
            "f-9", "exp-9", "Secret other project result", kind="negative_result",
            evaluation_id="eval-9", sources=(cite(),)))
        outbox.process()
        self.assertEqual(search_knowledge(index, WS, "secret other project result"), [])
        self.assertTrue(search_knowledge(index, OTHER_PROJECT, "secret other project result"))

    def test_from_legacy_downgrade_only_mapping(self):
        sources = (cite(),)
        failed = Finding.from_legacy(finding_id="f", run_ref="r", summary="s",
                                     outcome="failed", sources=sources,
                                     evaluation_id="eval-1")
        self.assertEqual(failed.kind, "negative_result")
        succeeded = Finding.from_legacy(finding_id="f", run_ref="r", summary="s",
                                        outcome="succeeded", sources=sources,
                                        evaluation_id="eval-1")
        self.assertEqual(succeeded.kind, "verified_result")
        # No evaluation reference: never promoted, whatever the outcome said.
        for outcome in ("failed", "succeeded", "inconclusive"):
            converted = Finding.from_legacy(finding_id="f", run_ref="r", summary="s",
                                            outcome=outcome, sources=sources)
            self.assertEqual(converted.kind, "observation", outcome)
        with self.assertRaises(ValueError):
            Finding.from_legacy(finding_id="f", run_ref="r", summary="s",
                                outcome="exploded", sources=sources)


class JobQueueTests(unittest.TestCase):
    def enqueue(self, queue, scope=WS, key="ingest:doc-1", text=EVIDENCE):
        return queue.enqueue(scope.project_id, key, SOURCE_INGEST,
                             {"workspace_id": str(scope.workspace_id),
                              "project_id": str(scope.project_id),
                              "document_id": "doc-1", "text": text},
                             workspace_id=scope.workspace_id)

    def test_enqueue_is_idempotent_per_operation_key(self):
        queue = JobQueue()
        first = self.enqueue(queue)
        self.assertIs(self.enqueue(queue), first)
        with self.assertRaises(ValueError):  # same key, different spec
            self.enqueue(queue, text="different text")

    def test_scoped_claim_returns_only_that_scopes_jobs(self):
        queue = JobQueue()
        mine = self.enqueue(queue, WS, "ingest:mine")
        self.enqueue(queue, OTHER_PROJECT, "ingest:theirs")
        claimed = queue.claim("w1", [SOURCE_INGEST], now=100.0,
                              workspace_id=WS.workspace_id, project_id=WS.project_id)
        self.assertEqual(claimed.id, mine.id)
        # The other scope's job is still queued and claimable in its scope.
        other = queue.claim("w1", [SOURCE_INGEST], now=100.0,
                            workspace_id=OTHER_PROJECT.workspace_id,
                            project_id=OTHER_PROJECT.project_id)
        self.assertIsNotNone(other)
        self.assertNotEqual(other.id, mine.id)

    def test_claim_respects_run_after_and_allowed_types(self):
        queue = JobQueue()
        job = queue.enqueue(WS.project_id, "ingest:later", SOURCE_INGEST, {},
                            workspace_id=WS.workspace_id, run_after=500.0)
        self.assertIsNone(queue.claim("w1", [SOURCE_INGEST], now=100.0))
        self.assertIsNone(queue.claim("w1", [KNOWLEDGE_INDEX], now=600.0))
        self.assertEqual(queue.claim("w1", [SOURCE_INGEST], now=600.0).id, job.id)

    def test_fencing_heartbeat_and_finish(self):
        queue = JobQueue()
        job = self.enqueue(queue)
        claimed = queue.claim("w1", [SOURCE_INGEST], now=100.0, lease_seconds=30.0)
        self.assertEqual(claimed.fencing_token, 1)
        self.assertFalse(queue.heartbeat(job.id, "w1", 99, now=110.0))
        self.assertFalse(queue.finish(job.id, "w2", 1, "succeeded", now=110.0))
        self.assertTrue(queue.heartbeat(job.id, "w1", 1, now=110.0, lease_seconds=30.0))
        self.assertEqual(queue.get(job.id).lease_until, 140.0)
        self.assertTrue(queue.finish(job.id, "w1", 1, "succeeded", now=120.0))
        self.assertEqual(queue.get(job.id).status, "succeeded")
        # A finished job cannot be finished again, even by its owner.
        self.assertFalse(queue.finish(job.id, "w1", 2, "failed", now=121.0))

    def test_expired_lease_reconciles_and_resolves(self):
        queue = JobQueue()
        job = self.enqueue(queue)
        queue.claim("w1", [SOURCE_INGEST], now=100.0, lease_seconds=10.0)
        expired = queue.reconcile_expired(now=200.0)
        self.assertEqual([j.id for j in expired], [job.id])
        reconciled = queue.get(job.id)
        self.assertEqual(reconciled.status, "reconciling")
        self.assertEqual(reconciled.last_error_code, "lease_expired")
        # The old owner lost the fence: it can neither heartbeat nor finish.
        self.assertFalse(queue.heartbeat(job.id, "w1", 1, now=201.0))
        self.assertFalse(queue.finish(job.id, "w1", 1, "succeeded", now=201.0))
        # Resolve with the current fence: retry later, then claim again.
        self.assertTrue(queue.resolve(job.id, reconciled.fencing_token, "queued",
                                      retry_at=300.0))
        reclaimed = queue.claim("w2", [SOURCE_INGEST], now=300.0)
        self.assertEqual(reclaimed.id, job.id)
        self.assertEqual(reclaimed.attempt_count, 2)


class WorkerLoopTests(unittest.TestCase):
    def run_worker(self, queue, index, outbox):
        return run_knowledge_worker(queue, index, outbox, worker_id="w1",
                                    max_idle_cycles=1, now_fn=lambda: 1000.0,
                                    sleep_fn=lambda seconds: None)

    def enqueue_ingest(self, queue, key, text, scope=WS):
        return queue.enqueue(scope.project_id, key, SOURCE_INGEST,
                             {"workspace_id": str(scope.workspace_id),
                              "project_id": str(scope.project_id),
                              "document_id": "doc-job", "text": text},
                             workspace_id=scope.workspace_id)

    def test_ingest_job_executes_and_document_becomes_searchable(self):
        index = KnowledgeIndex(test_corpus=True)
        outbox = FindingOutbox(index)
        queue = JobQueue()
        job = self.enqueue_ingest(queue, "ingest:doc-job",
                                  "Quantum tunnelling notes for the worker loop test.")
        stats = self.run_worker(queue, index, outbox)
        self.assertEqual(stats.succeeded, 1)
        self.assertEqual(stats.failed, 0)
        self.assertEqual(queue.get(job.id).status, "succeeded")
        hits = search_knowledge(index, WS, "quantum tunnelling worker loop",
                                KnowledgeRetrievalSettings(retrieval_mode="bm25"))
        self.assertEqual([hit.document_id for hit in hits], ["doc-job"])

    def test_index_job_records_and_indexes_a_negative_finding(self):
        index = KnowledgeIndex(test_corpus=True)
        outbox = FindingOutbox(index)
        queue = JobQueue()
        job = queue.enqueue(WS.project_id, "index:f-neg", KNOWLEDGE_INDEX,
                            {"workspace_id": str(WS.workspace_id),
                             "project_id": str(WS.project_id),
                             "finding": {
                                 "finding_id": "f-neg", "run_ref": "exp-7",
                                 "summary": "Hybrid fusion degraded recall on narrow queries",
                                 "kind": "negative_result", "evaluation_id": "eval-7",
                                 "sources": [{"source_id": "doc-evidence",
                                              "source_version_id": "sv-1",
                                              "chunk_id": "chunk-1",
                                              "locator": "paragraph 1"}]}},
                            workspace_id=WS.workspace_id)
        stats = self.run_worker(queue, index, outbox)
        self.assertEqual(stats.succeeded, 1)
        self.assertEqual(queue.get(job.id).status, "succeeded")
        hits = search_knowledge(index, WS, "hybrid fusion degraded recall",
                                KnowledgeRetrievalSettings(retrieval_mode="bm25"))
        self.assertEqual([hit.document_id for hit in hits], ["finding:f-neg"])

    def test_failed_job_is_finished_failed_and_the_loop_continues(self):
        index = KnowledgeIndex(test_corpus=True)
        outbox = FindingOutbox(index)
        queue = JobQueue()
        bad = self.enqueue_ingest(queue, "ingest:bad", "   ")
        good = self.enqueue_ingest(queue, "ingest:good",
                                    "A perfectly ingestible document about worker loops.")
        stats = self.run_worker(queue, index, outbox)
        self.assertEqual(stats.failed, 1)
        self.assertEqual(stats.succeeded, 1)
        self.assertEqual(queue.get(bad.id).status, "failed")
        self.assertEqual(queue.get(bad.id).last_error_code, "handler_error")
        self.assertEqual(queue.get(good.id).status, "succeeded")

    def test_idle_cycles_drain_the_findings_outbox(self):
        index = build_index()
        outbox = FindingOutbox(index)
        outbox.record(WS, Finding("f-idle", "exp-1", "Idle drain finding about outbox loops",
                                  kind="observation", sources=(cite(),)))
        stats = self.run_worker(JobQueue(), index, outbox)
        self.assertEqual(stats.outbox_applied, 1)
        self.assertEqual(stats.succeeded, 0)
        hits = search_knowledge(index, WS, "idle drain finding outbox",
                                KnowledgeRetrievalSettings(retrieval_mode="bm25"))
        self.assertEqual([hit.document_id for hit in hits], ["finding:f-idle"])


if __name__ == "__main__":
    unittest.main()
