"""Resolve bounded draft tool evidence against the authoritative project scope."""

from hashlib import sha256
from uuid import UUID

from ..agents.contracts import DevelopmentSourceExcerpt, ProjectFindingEvidence


def search_project_findings(jobs, scope, query):
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT f.campaign_id, f.id, f.revision, left(f.body, 1500)
            FROM ar.research_findings f JOIN ar.projects p
                ON (p.workspace_id, p.id) = (f.workspace_id, f.project_id)
            CROSS JOIN plainto_tsquery('simple', %s) AS input(terms)
            WHERE (f.workspace_id, f.project_id) = (%s, %s) AND p.status = 'active'
                AND f.campaign_id <> %s AND f.status = 'active' AND f.agent_id IS NOT NULL
                AND f.evaluation_id IS NULL AND f.kind IN ('observation', 'hypothesis')
                AND btrim(f.body) <> ''
                AND to_tsvector('simple', f.title || ' ' || f.body) @@ input.terms
            ORDER BY ts_rank(to_tsvector('simple', f.title || ' ' || f.body), input.terms) DESC, f.campaign_id, f.id LIMIT 5
        """, (query, scope.workspace_id, scope.project_id, scope.campaign_id))
        return [ProjectFindingEvidence(campaign_id=campaign, finding_id=finding, revision=revision, summary=summary)
                for campaign, finding, revision, summary in cursor.fetchall()]


class ProjectEvidenceUnavailable(PermissionError):
    """A previously resolved source no longer belongs to the active research scope."""


def project_source_versions_active(jobs, scope, version_ids):
    """Revalidate scoped evidence versions before replaying their pinned excerpts."""
    if not version_ids:
        return True
    versions = {UUID(value) for value in version_ids}
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT v.id FROM ar.source_versions v
            JOIN ar.sources s ON (s.workspace_id, s.project_id, s.id) =
                                 (v.workspace_id, v.project_id, v.source_id)
            JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                                   (v.workspace_id, v.project_id, v.parsed_artifact_id)
            JOIN ar.projects p ON (p.workspace_id, p.id) = (v.workspace_id, v.project_id)
            WHERE (v.workspace_id, v.project_id) = (%s, %s) AND v.id = ANY(%s::uuid[])
              AND p.status = 'active' AND s.status = 'active' AND v.status = 'ready' AND a.status = 'ready'
        """, (scope.workspace_id, scope.project_id, list(versions)))
        return {row[0] for row in cursor.fetchall()} == versions


def selected_source_excerpts(jobs, scope, index, query, version_ids):
    """Resolve only explicitly pinned versions. Never substitute another project hit."""
    if index is None:
        raise ProjectEvidenceUnavailable("Document search is unavailable for this worker.")
    selected = []
    for value in version_ids:
        version = UUID(str(value))
        hits = search_project_sources(jobs, scope, index, query, source_id=version)
        if not hits or hits[0].source_version_id != version:
            raise ProjectEvidenceUnavailable("A selected document is unavailable. Check its project index.")
        source = hits[0]
        excerpt = source.excerpt[:min(900, 3600 // len(version_ids))]
        selected.append({"id": str(source.chunk_id), "version_id": str(version), "name": source.name,
                         "excerpt": excerpt, "excerpt_sha256": sha256(excerpt.encode()).hexdigest()})
    return selected


def search_project_sources(jobs, scope, index, query, *, source_id=None):
    ids = scope.workspace_id, scope.project_id
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT latest.id, latest.corpus_version_id FROM (
                SELECT DISTINCT ON (b.corpus_version_id)
                    b.id, b.corpus_version_id, b.ready_at
                FROM ar.search_builds b
                JOIN ar.corpus_versions c ON (c.workspace_id, c.project_id, c.id) =
                    (b.workspace_id, b.project_id, b.corpus_version_id)
                JOIN ar.projects p ON (p.workspace_id, p.id) = (b.workspace_id, b.project_id)
                WHERE (b.workspace_id, b.project_id) = (%s, %s) AND p.status = 'active'
                    AND b.purpose = 'knowledge' AND b.status = 'ready' AND c.status = 'frozen'
                    AND (%s::uuid IS NULL OR EXISTS (SELECT FROM ar.corpus_documents doc
                        WHERE (doc.workspace_id, doc.project_id, doc.corpus_version_id) =
                            (c.workspace_id, c.project_id, c.id)
                        AND %s IN (doc.source_id, doc.source_version_id)))
                ORDER BY b.corpus_version_id, b.ready_at DESC NULLS LAST, b.id
            ) latest ORDER BY latest.ready_at DESC NULLS LAST, latest.id LIMIT 4
        """, (*ids, source_id, source_id))
        builds = cursor.fetchall()
    hits = []
    for build, corpus in builds:
        matched = (index.search(scope, build, query, 5, mode="bm25") if source_id is None else
                   index.search_source(scope, build, "source_version_id", source_id) or
                   index.search_source(scope, build, "source_id", source_id))
        for item in matched:
            hits.append((corpus, UUID(item["source_id"]), UUID(item["source_version_id"]), item))
    if not hits:
        return []
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT doc.corpus_version_id, doc.source_id, doc.source_version_id
            FROM ar.corpus_documents doc
            JOIN ar.sources s ON (s.workspace_id, s.project_id, s.id) = (doc.workspace_id, doc.project_id, doc.source_id)
            JOIN ar.source_versions v ON (v.workspace_id, v.project_id, v.id) =
                (doc.workspace_id, doc.project_id, doc.source_version_id)
            JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                (v.workspace_id, v.project_id, v.parsed_artifact_id)
            JOIN ar.projects p ON (p.workspace_id, p.id) = (doc.workspace_id, doc.project_id)
            WHERE (doc.workspace_id, doc.project_id) = (%s, %s)
                AND doc.corpus_version_id = ANY(%s::uuid[]) AND doc.source_version_id = ANY(%s::uuid[])
                AND s.status = 'active' AND v.status = 'ready' AND a.status = 'ready' AND p.status = 'active'
        """, (*ids, list({row[0] for row in hits}), list({row[2] for row in hits})))
        active = set(cursor.fetchall())
    results = {}
    for corpus, source, version, item in hits:
        if (corpus, source, version) not in active or (source_id is not None and source_id not in (source, version)):
            continue
        excerpt = item["excerpt"][:900]
        results.setdefault(item["chunk_id"], DevelopmentSourceExcerpt(
            document_id=source, source_version_id=version, name=item["source_name"][:240],
            excerpt=excerpt, excerpt_sha256=sha256(excerpt.encode()).hexdigest(),
            start_char=None, chunk_id=item["chunk_id"],
        ))
    return list(results.values())[:1 if source_id is not None else 5]
