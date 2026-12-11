"""Trusted CTX-KNOW-01 probe for the networkless benchmark guest only.

No candidate loader or host subprocess is provided here. The guest's trusted
controller passes the staged KnowledgeIndex class and its UUID scope type.
"""

from uuid import UUID


class _DeliberateEmbeddingFailure(RuntimeError):
    pass


class _CountingEmbedder:
    dimension = 64
    test_double = True
    model_version = "ctx-know-01-probe-v1"

    def __init__(self):
        self.calls = 0
        self.fail_on = None

    def embed(self, _):
        self.calls += 1
        if self.calls == self.fail_on:
            raise _DeliberateEmbeddingFailure("synthetic embedding interruption")
        return (float(self.calls),) * self.dimension


_A = "Alpha observation 000\n\nSecond paragraph with sufficient characters.\n\nThird paragraph identical."
_B = "Beta replacement content\n\nSeparate replacement paragraph.\n\nA final different sentence."
_C = "Gamma replacement sample\n\nTwo independent pieces for an interrupted embedding.\n\nThird piece here."
_DOC = "fixture-document-01"


def _scope(scope_type, workspace=1, project=2):
    return scope_type(workspace_id=UUID(int=workspace), project_id=UUID(int=project))


def _active(index, scope, document=_DOC):
    return tuple(sorted(chunk.chunk_id for chunk in index.active_chunks(scope) if chunk.document_id == document))


def _resuming(index_type, scope_type):
    encoder = _CountingEmbedder()
    index = index_type(encoder, test_corpus=True)
    scope = _scope(scope_type)
    a = index.ingest(scope, _DOC, _A, chunk_size=32, chunk_overlap=4)
    saved_count = encoder.calls
    equivalent = index.ingest(scope, _DOC, _A.replace("\n", "\r\n"), chunk_size=32, chunk_overlap=4)
    same = (a.created and bool(a.chunk_ids) and a.version_id == equivalent.version_id
            and a.chunk_ids == equivalent.chunk_ids and not equivalent.created and equivalent.stale_version_id is None
            and encoder.calls == saved_count)
    b = index.ingest(scope, _DOC, _B, chunk_size=32, chunk_overlap=4)
    before_return = encoder.calls
    version_transition = (b.created and b.version_id != a.version_id and b.stale_version_id == a.version_id
                          and index.version_status(a.version_id) == "stale")
    encoder.fail_on = before_return + 1
    try:
        restored = index.ingest(scope, _DOC, _A, chunk_size=32, chunk_overlap=4)
    except _DeliberateEmbeddingFailure:
        return {"unchanged_normalized_input": same, "new_content_stales_prior": version_transition,
                "a_b_a_preserves_ids": False, "a_b_a_reuses_without_embedding": False,
                "a_b_a_replaces_active_only": False, "repeated_reactivation": False}
    exact = restored.version_id == a.version_id and restored.chunk_ids == a.chunk_ids
    no_call = encoder.calls == before_return and not restored.created
    active = (restored.stale_version_id == b.version_id and index.version_status(a.version_id) == "ready"
              and index.version_status(b.version_id) == "stale" and _active(index, scope) == tuple(sorted(a.chunk_ids)))
    encoder.fail_on = None
    before_again = encoder.calls
    switch_back = index.ingest(scope, _DOC, _B, chunk_size=32, chunk_overlap=4)
    again = (switch_back.version_id == b.version_id and switch_back.chunk_ids == b.chunk_ids and
             not switch_back.created and switch_back.stale_version_id == a.version_id and encoder.calls == before_again and
             index.version_status(a.version_id) == "stale" and index.version_status(b.version_id) == "ready")
    return {"unchanged_normalized_input": same, "new_content_stales_prior": version_transition,
            "a_b_a_preserves_ids": exact, "a_b_a_reuses_without_embedding": no_call,
            "a_b_a_replaces_active_only": active, "repeated_reactivation": again}


def _recovering(index_type, scope_type):
    encoder = _CountingEmbedder()
    index = index_type(encoder, test_corpus=True)
    scope = _scope(scope_type)
    prior = index.ingest(scope, _DOC, _A, chunk_size=28, chunk_overlap=4)
    prior_fingerprint = index.fingerprint(scope)
    encoder.fail_on = encoder.calls + 2
    interrupted = False
    try:
        index.ingest(scope, _DOC, _C, chunk_size=28, chunk_overlap=4)
    except _DeliberateEmbeddingFailure:
        interrupted = True
    unchanged = (interrupted and encoder.calls == encoder.fail_on and index.version_status(prior.version_id) == "ready"
                 and index.fingerprint(scope) == prior_fingerprint and _active(index, scope) == tuple(sorted(prior.chunk_ids)))
    encoder.fail_on = None
    recovered = index.ingest(scope, _DOC, _C, chunk_size=28, chunk_overlap=4)
    retry = (recovered.created and recovered.version_id != prior.version_id and recovered.stale_version_id == prior.version_id
             and index.version_status(prior.version_id) == "stale"
             and index.version_status(recovered.version_id) == "ready"
             and _active(index, scope) == tuple(sorted(recovered.chunk_ids)))
    before_again = encoder.calls
    reset = index.ingest(scope, _DOC, _A, chunk_size=28, chunk_overlap=4)
    return {"failed_new_embedding_preserves_active_previous": unchanged, "retry_creates_exact_new_version": retry,
            "recovery_keeps_prior_version_reusable": (
                not reset.created and reset.version_id == prior.version_id and reset.chunk_ids == prior.chunk_ids
                and reset.stale_version_id == recovered.version_id and encoder.calls == before_again
            )}


def _separation(index_type, scope_type):
    encoder = _CountingEmbedder()
    index = index_type(encoder, test_corpus=True)
    first, other = _scope(scope_type), _scope(scope_type, project=3)
    a = index.ingest(first, _DOC, _A, chunk_size=22, chunk_overlap=4)
    cross_project = index.ingest(other, _DOC, _A, chunk_size=22, chunk_overlap=4)
    cross_doc = index.ingest(first, "fixture-document-02", _A, chunk_size=22, chunk_overlap=4)
    version_separation = len({a.version_id, cross_project.version_id, cross_doc.version_id}) == 3
    changed_config = index.ingest(first, _DOC, _A, chunk_size=34, chunk_overlap=4)
    call_count = encoder.calls
    original_config = index.ingest(first, _DOC, _A, chunk_size=22, chunk_overlap=4)
    return {"scope_and_document_isolation": (version_separation and
                _active(index, other) == tuple(sorted(cross_project.chunk_ids)) and
                _active(index, first, "fixture-document-02") == tuple(sorted(cross_doc.chunk_ids))),
            "splitter_variants_independently_reusable": (
                changed_config.created and changed_config.version_id != a.version_id and
                original_config.version_id == a.version_id and original_config.chunk_ids == a.chunk_ids and
                not original_config.created and encoder.calls == call_count
            )}


def probe_knowledge_reuse(index_type, scope_type):
    """Return only behavioral check flags; never return candidate source or exception messages."""
    checks = {}
    for name, probe in (("reuse", _resuming), ("recovery", _recovering), ("isolation", _separation)):
        try:
            checks.update(probe(index_type, scope_type))
        except Exception:
            checks[f"{name}_probe_completed"] = False
    return {"schema": "ctx-know-01-probe-v1", "passed": bool(checks) and all(checks.values()), "checks": checks}
