"""PostgreSQL source and corpus metadata over exact MinIO objects."""

import json
from uuid import uuid4, uuid5

from ..experiments.candidate import OPENSEARCH_BM25_PROTOCOL
from ..experiments.local_word_vectors import SEMANTIC_PROTOCOL_PREFIX
from ..kernel import Problem, fingerprint
from .contracts import (
    ArtifactView, CorpusDocumentView, CorpusView, DatasetImportView, DatasetVersionView,
    ProtocolView, SourceVersionView, SplitSummary,
)
from .object_storage import ObjectRef, ObjectStorageError, baseline_source_metadata_eligible, sha256_hex

_SOURCE_VERSIONS = """
    SELECT v.id, s.id AS source_id, s.name,
        CASE v.parser_version WHEN 'browser-text-v1' THEN 'text'
            WHEN 'browser-markdown-v1' THEN 'markdown' ELSE s.kind END,
        v.revision, v.content_sha256, a.size_bytes
    FROM ar.sources s
    JOIN ar.source_versions v ON (v.workspace_id, v.project_id, v.source_id) =
        (s.workspace_id, s.project_id, s.id)
    JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
        (v.workspace_id, v.project_id, v.parsed_artifact_id)
    WHERE (s.workspace_id, s.project_id) = (%s, %s)
        AND s.status IN ('active', 'archived') AND v.status = 'ready' AND a.status = 'ready'
"""


def reference_ids(scope, url, digest):
    source = uuid5(scope.project_id, "public-reference:" + url)
    return source, uuid5(source, digest)


class PostgresContentCatalog:
    def __init__(self, authorize, *, semantic_profile=None):
        self._authorize = authorize
        self.semantic_profile = semantic_profile

    @staticmethod
    def _scope(scope):
        return scope.workspace_id, scope.project_id

    def artifacts(self, scope, who, *, after=None, limit=51, artifact=None):
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return []
            cursor, _ = authorized
            cursor.execute("""
                SELECT id, metadata->>'name', media_type, bucket, object_key, object_version, sha256, size_bytes,
                       retention_until IS NULL OR retention_until>clock_timestamp()
                FROM ar.artifacts WHERE (workspace_id, project_id) = (%s, %s)
                    AND kind = 'manual_evidence' AND bucket = 'ar-artifacts' AND status = 'ready'
                    AND (%s::uuid IS NULL OR id = %s) AND (%s::uuid IS NULL OR id >= %s)
                ORDER BY id LIMIT %s
            """, (*self._scope(scope), artifact, artifact, after, after, limit))
            records = []
            for ident, name, media_type, bucket, key, version, digest, size, retained in cursor.fetchall():
                ref = ObjectRef(bucket, key, version, digest, size)
                eligible = retained and baseline_source_metadata_eligible(*self._scope(scope), ref, media_type)
                records.append((ArtifactView(id=ident, workspace_id=scope.workspace_id, project_id=scope.project_id,
                                             name=name, media_type=media_type, content_sha256=digest, size_bytes=size,
                                             reference_baseline_source_eligible=True if eligible else None), ref))
            return records

    def register_artifact(self, scope, who, storage, body, content, key, *, stage_reference=False):
        checksum = sha256_hex(content)
        digest = fingerprint([body.name, body.media_type, checksum]
                             + (["reference-workspaces"] if stage_reference else []))

        def prepare(_):
            suffix = f"reference-workspaces/{checksum}" if stage_reference else f"manual/{digest}"
            object_key = f"{scope.workspace_id}/{scope.project_id}/{suffix}"
            version = storage.put("ar-artifacts", object_key, content)
            return ObjectRef("ar-artifacts", object_key, version, checksum, len(content))

        def save(cursor, ref):
            cursor.execute("""
                INSERT INTO ar.artifacts (workspace_id, project_id, kind, bucket, object_key, object_version,
                    sha256, size_bytes, media_type, metadata, status)
                VALUES (%s, %s, 'manual_evidence', %s, %s, %s, %s, %s, %s, %s::jsonb, 'ready')
                ON CONFLICT (bucket, object_key, object_version) DO NOTHING
            """, (*self._scope(scope), ref.bucket, ref.key, ref.version_id, ref.sha256, ref.size_bytes,
                  body.media_type, json.dumps({"name": body.name})))
            cursor.execute("""
                SELECT id FROM ar.artifacts WHERE (workspace_id, project_id, bucket, object_key, object_version) =
                    (%s, %s, %s, %s, %s) AND kind = 'manual_evidence' AND status = 'ready'
            """, (*self._scope(scope), ref.bucket, ref.key, ref.version_id))
            row = cursor.fetchone()
            if row is None:
                raise ObjectStorageError("The stored evidence object has no ready artifact record.")
            return row[0]

        ident = self._write(scope, who, "artifact", key, digest, save, prepare=prepare)
        records = self.artifacts(scope, who, artifact=ident, limit=1) if ident else []
        return records[0][0] if records else None

    @staticmethod
    def _splits(value):
        return [SplitSummary(split=split, question_count=count, sha256=digest)
                for split, count, digest in value]

    def datasets(self, scope, who, dataset_id=None, *, version_id=None, after=None, limit=None):
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return []
            cursor, _ = authorized
            if dataset_id is None:
                selection = """
                    SELECT d.workspace_id, d.project_id, d.id AS dataset_id, d.name,
                        v.id, v.corpus_version_id, v.revision
                    FROM ar.datasets d
                    JOIN LATERAL (
                        SELECT v.id, v.corpus_version_id, v.revision
                        FROM ar.dataset_versions v
                        WHERE (v.workspace_id, v.project_id, v.dataset_id) = (d.workspace_id, d.project_id, d.id)
                            AND v.status = 'frozen'
                        ORDER BY v.revision DESC LIMIT 1
                    ) v ON true
                    WHERE (d.workspace_id, d.project_id) = (%s, %s)
                        AND (%s::uuid IS NULL OR d.id >= %s)
                    ORDER BY d.id LIMIT %s
                """
                params = (*self._scope(scope), after, after, limit)
            else:
                selection = """
                    SELECT d.workspace_id, d.project_id, d.id AS dataset_id, d.name,
                        v.id, v.corpus_version_id, v.revision
                    FROM ar.datasets d
                    JOIN ar.dataset_versions v ON (v.workspace_id, v.project_id, v.dataset_id) =
                        (d.workspace_id, d.project_id, d.id)
                    WHERE (d.workspace_id, d.project_id, d.id) = (%s, %s, %s) AND v.status = 'frozen'
                        AND (%s::uuid IS NULL OR v.id = %s)
                        AND (%s::uuid IS NULL OR v.revision >= (
                            SELECT a.revision FROM ar.dataset_versions a
                            WHERE (a.workspace_id, a.project_id, a.dataset_id, a.id) =
                                (d.workspace_id, d.project_id, d.id, %s) AND a.status = 'frozen'
                        ))
                    ORDER BY v.revision LIMIT %s
                """
                params = (*self._scope(scope), dataset_id, version_id, version_id, after, after, limit)
            cursor.execute("WITH selected AS (" + selection + """)
                SELECT v.dataset_id, v.id, v.name, v.corpus_version_id,
                    jsonb_agg(jsonb_build_array(s.split, s.query_count, s.split_sha256) ORDER BY s.split)
                FROM selected v
                JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
                    (v.workspace_id, v.project_id, v.id)
                GROUP BY v.dataset_id, v.id, v.name, v.corpus_version_id, v.revision
                ORDER BY v.dataset_id, v.revision
            """, params)
            return [DatasetVersionView(dataset_id=dataset, id=version, name=name, corpus_version_id=corpus,
                                       splits=self._splits(splits),
                                       verification_status="development_only" if corpus is None else "frozen")
                    for dataset, version, name, corpus, splits in cursor.fetchall()]

    def dataset_imports(self, scope, who, import_id=None):
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return []
            cursor, _ = authorized
            cursor.execute("""
                SELECT id, dataset_id, name, status FROM ar.benchmark_imports
                WHERE (workspace_id, project_id) = (%s, %s) AND (%s::uuid IS NULL OR id = %s)
                ORDER BY (status = 'queued') DESC, created_at DESC, id DESC LIMIT 20
            """, (*self._scope(scope), import_id, import_id))
            return [DatasetImportView(id=ident, dataset_id=dataset, name=name, status=status)
                    for ident, dataset, name, status in cursor.fetchall()]

    def queue_dataset_import(self, scope, who, key, *, name, corpus_id, dataset_id, content, classification):
        digest = fingerprint([name, str(corpus_id), str(dataset_id), classification, sha256_hex(content)])

        def save(cursor):
            cursor.execute("""
                SELECT 1 FROM ar.corpus_versions
                WHERE (workspace_id, project_id, id) = (%s, %s, %s) AND status = 'frozen'
            """, (*self._scope(scope), corpus_id))
            if cursor.fetchone() is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Frozen corpus not found.")
            if dataset_id is not None:
                cursor.execute("""
                    SELECT name FROM ar.datasets WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                """, (*self._scope(scope), dataset_id))
                row = cursor.fetchone()
                if row is None:
                    raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Dataset not found.")
                if row[0] != name:
                    raise Problem(422, "DATASET_NAME_MISMATCH", "Validation Failed", "Use the existing dataset name.")
            ident = uuid4()
            cursor.execute("""
                INSERT INTO ar.benchmark_imports (workspace_id, project_id, id, corpus_id, dataset_id, name, content)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (*self._scope(scope), ident, corpus_id, dataset_id or uuid4(), name, content))
            return ident

        ident = self._write(scope, who, "dataset_import", key, digest, save)
        return next(iter(self.dataset_imports(scope, who, ident)), None) if ident else None

    def numeric_import_ready(self, scope, who):
        with self._authorize(scope.workspace_id, who) as authorized:
            return bool(authorized and self._numeric_import_ready(authorized[0], scope))

    def _numeric_import_ready(self, cursor, scope):
        cursor.execute("""
            SELECT EXISTS(SELECT FROM ar.worker_health
                WHERE (workspace_id,project_id)=(%s,%s) AND capability='numeric_import'
                  AND state='ready' AND expires_at>clock_timestamp())
        """, self._scope(scope))
        return cursor.fetchone() == (True,)

    def queue_development_inputs(self, scope, who, key, *, name, content, spec):
        digest = fingerprint([name, "development_inputs", spec])

        return self._queue_prepared_inputs(scope, who, key, name, digest, lambda _: (content, spec))

    def named_development_import(self, scope, who, name):
        """Only resolve an unambiguous, already frozen numeric import in this project."""
        with self._authorize(scope.workspace_id, who, write=True) as authorized:
            if not authorized:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT b.id, b.dataset_id, b.name FROM ar.benchmark_imports b
                JOIN ar.dataset_versions v ON (v.workspace_id,v.project_id,v.dataset_id) =
                    (b.workspace_id,b.project_id,b.dataset_id) AND v.id=b.id
                JOIN ar.projects p ON (p.workspace_id,p.id) = (b.workspace_id,b.project_id)
                WHERE (b.workspace_id,b.project_id) = (%s,%s) AND p.status='active'
                    AND b.status='ready' AND lower(b.name)=ANY(%s)
                    AND v.status='frozen' AND v.corpus_version_id IS NULL
                LIMIT 2
            """, (*self._scope(scope), [n.lower() for n in ((name,) if isinstance(name, str) else name)]))
            rows = cursor.fetchall()
            if len(rows) > 1:
                raise Problem(409, "DATASET_NAME_AMBIGUOUS", "Dataset unavailable",
                              "Select a specific prepared dataset version in this project.")
            if len(rows) == 1:
                ident, dataset, title = rows[0]
                return DatasetImportView(id=ident, dataset_id=dataset, name=title, status="ready")
        return None

    def exact_development_import(self, scope, who, version_id):
        """Resolve only a ready scoped numeric version with its immutable feature receipt."""
        with self._authorize(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT b.id,b.dataset_id,b.name FROM ar.benchmark_imports b
                JOIN ar.dataset_versions v ON (v.workspace_id,v.project_id,v.dataset_id,v.id)
                    =(b.workspace_id,b.project_id,b.dataset_id,b.id)
                JOIN ar.projects p ON (p.workspace_id,p.id)=(b.workspace_id,b.project_id)
                WHERE (b.workspace_id,b.project_id,b.id)=(%s,%s,%s)
                  AND p.status='active' AND b.status='ready'
                  AND v.status='frozen' AND v.input_kind='numeric_development'
                  AND ar.has_numeric_development_feature_receipt(
                      v.workspace_id,v.project_id,v.dataset_id,v.id,v.manifest_sha256::text)
            """, (*self._scope(scope), version_id))
            if row := cursor.fetchone():
                return DatasetImportView(id=row[0], dataset_id=row[1], name=row[2], status="ready")
        return None

    def discover_development_inputs(self, scope, who, key, name, source, fetch, *, catalog_table=None):
        from ..evaluation.dataset_discovery import (ConfiguredDevelopmentBundle, ConfiguredTabularDataset,
                                                     registered_source, source_allowed)
        adapter = registered_source(source)
        if catalog_table is not None:
            from ..evaluation.public_catalog import CatalogTable, HOST
            from ..evaluation.dataset_discovery import _allowed_hosts
            if (type(catalog_table) is not CatalogTable or HOST not in _allowed_hosts()
                    or source != catalog_table.SOURCE or name != catalog_table.NAME):
                raise Problem(403, "DATASET_SOURCE_DISABLED", "Forbidden", "Catalog import is unavailable.")
            adapter = catalog_table
            fetch = adapter.fetch_bundle
        if adapter is None:
            raise Problem(422, "DATASET_SOURCE_UNSUPPORTED", "Dataset unavailable",
                          "No compatible registered source is available.")
        if isinstance(adapter, ConfiguredDevelopmentBundle) and not source_allowed(adapter, scope):
            raise Problem(403, "DATASET_SOURCE_DISABLED", "Forbidden", "The configured source is not enabled.")
        from ..evaluation.dataset_discovery import discovery_digest
        digest = discovery_digest(adapter, source)

        def reusable(cursor):
            # Only the server discovery path emits this request hash. A name or
            # source declaration supplied by an uploader cannot stand in for it.
            cursor.execute("""
                SELECT b.id FROM ar.benchmark_imports b
                WHERE (b.workspace_id,b.project_id) = (%s,%s)
                  AND EXISTS (SELECT FROM ar.content_requests r
                    WHERE (r.workspace_id,r.project_id,r.result_id) = (b.workspace_id,b.project_id,b.id)
                      AND r.operation='dataset_import' AND r.request_sha256=%s)
                  AND (b.status='queued' OR (b.status='ready'
                    AND (%s OR b.created_at >= now() - interval '24 hours')
                    AND EXISTS (SELECT FROM ar.dataset_versions v
                      WHERE (v.workspace_id,v.project_id,v.dataset_id)=(b.workspace_id,b.project_id,b.dataset_id)
                        AND v.id=b.id AND v.status='frozen' AND v.corpus_version_id IS NULL
                        AND ar.has_numeric_development_feature_receipt(
                            v.workspace_id,v.project_id,v.dataset_id,v.id,v.manifest_sha256::text))))
                ORDER BY (b.status='ready') DESC, b.created_at DESC, b.id LIMIT 1
            """, (*self._scope(scope), digest, adapter.REVISION is not None))
            return row[0] if (row := cursor.fetchone()) else None

        def prepare(existing):
            if existing:
                return None
            from hashlib import sha256
            from http.client import HTTPException
            from ..evaluation.development_inputs import prepare_development_inputs
            try:
                content = fetch()
                spec = {"source_sha256": sha256(content).hexdigest()}
                if (isinstance(adapter, ConfiguredDevelopmentBundle)
                        and not isinstance(adapter, ConfiguredTabularDataset)
                        and spec["source_sha256"] != adapter.digest):
                    raise ValueError("The configured dataset bundle changed.")
                validated = prepare_development_inputs(content, **spec)
                declaration = json.loads(validated.source_declaration)
                expected = adapter.ORIGIN
                if declaration["origin"] != expected or declaration["reference"] != source:
                    raise ValueError("Unexpected dataset provenance.")
                if isinstance(adapter, ConfiguredTabularDataset) and (
                        declaration["source_sha256"] != adapter.digest or declaration["license"] != adapter.license):
                    raise ValueError("The prepared table does not match its approved source provenance.")
            except (HTTPException, OSError, ValueError) as error:
                raise Problem(503, "DATASET_SOURCE_UNAVAILABLE", "Dataset unavailable",
                              "The public observations could not be retrieved and validated.") from error
            return content, spec

        return self._queue_prepared_inputs(scope, who, key, name, digest, prepare, reusable=reusable)

    def _queue_prepared_inputs(self, scope, who, key, name, digest, prepare, *, reusable=None):
        def ready(cursor):
            if reusable and (existing := reusable(cursor)):
                return existing
            if not self._numeric_import_ready(cursor, scope):
                raise Problem(409, "NUMERIC_IMPORT_UNAVAILABLE", "Conflict",
                              "The project's trusted numeric importer is not ready.")

        def save(cursor, prepared):
            # The project lock in _write serializes publication across actors and plans.
            if existing := ready(cursor):
                return existing
            if prepared is None:
                raise Problem(409, "DATASET_IMPORT_CHANGED", "Conflict", "The dataset changed. Retry acquisition.")
            content, spec = prepared
            ident = uuid4()
            cursor.execute("""
                INSERT INTO ar.benchmark_imports
                    (workspace_id, project_id, id, dataset_id, name, content, numeric_spec)
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            """, (*self._scope(scope), ident, uuid4(), name, content, json.dumps(spec)))
            return ident

        ident = self._write(scope, who, "dataset_import", key, digest, save, prepare=prepare, preflight=ready)
        return next(iter(self.dataset_imports(scope, who, ident)), None) if ident else None

    def protocols(self, scope, who, protocol_id=None, *, after=None, limit=None):
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return []
            cursor, _ = authorized
            cursor.execute("""
                WITH selected AS (
                    SELECT p.workspace_id, p.project_id, p.id, p.name, p.dataset_version_id,
                        v.corpus_version_id, p.minimum_gain, p.constraints, p.operator_version
                    FROM ar.evaluation_protocols p
                    JOIN ar.dataset_versions v ON (v.workspace_id, v.project_id, v.id) =
                        (p.workspace_id, p.project_id, p.dataset_version_id)
                    WHERE (p.workspace_id, p.project_id) = (%s, %s) AND v.status = 'frozen'
                        AND p.primary_metric = 'recall_at_10' AND p.direction = 'maximize'
                        AND p.reporting_cutoff = 10 AND ar.supports_retrieval_constraints(p.constraints)
                        AND (%s::uuid IS NULL OR p.id = %s) AND (%s::uuid IS NULL OR p.id >= %s)
                    ORDER BY p.id LIMIT %s
                )
                SELECT p.id, p.name, p.dataset_version_id, p.corpus_version_id, p.minimum_gain, p.constraints,
                       p.operator_version,
                       jsonb_agg(jsonb_build_array(s.split, s.query_count, s.split_sha256) ORDER BY s.split)
                FROM selected p
                JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
                    (p.workspace_id, p.project_id, p.dataset_version_id)
                GROUP BY p.id, p.name, p.dataset_version_id, p.corpus_version_id, p.minimum_gain, p.constraints,
                         p.operator_version
                ORDER BY p.id
            """, (*self._scope(scope), protocol_id, protocol_id, after, after, limit))
            return [ProtocolView(id=ident, name=name, dataset_version_id=dataset, corpus_version_id=corpus,
                                 minimum_gain=gain, constraints=constraints, splits=self._splits(splits),
                                 retrieval_operator="semantic" if operator.startswith(SEMANTIC_PROTOCOL_PREFIX) else "bm25",
                                 verification_status="frozen")
                    for ident, name, dataset, corpus, gain, constraints, operator, splits in cursor.fetchall()]

    def create_protocol(self, scope, who, body, key):
        constraints = body.constraints.model_dump(mode="json", exclude_none=True)
        effective = body.model_dump(mode="json", exclude={"constraints", "retrieval_operator"})
        if constraints:
            effective["constraints"] = constraints
        request_digest = fingerprint(effective)
        operator = OPENSEARCH_BM25_PROTOCOL
        if body.retrieval_operator == "semantic":
            if self.semantic_profile is None:
                raise Problem(422, "SEMANTIC_OPERATOR_UNAVAILABLE", "Validation Failed",
                              "Configure a verified local retrieval model before pinning a semantic protocol.")
            operator = self.semantic_profile
            effective["retrieval_operator"] = operator
            request_digest = fingerprint(effective)
        evaluator = "eval-v1"
        digest = fingerprint([request_digest, operator, evaluator, "recall_at_10", 10])

        def save(cursor):
            cursor.execute("""
                SELECT 1 FROM ar.dataset_versions v JOIN ar.corpus_versions c
                    ON (c.workspace_id, c.project_id, c.id) = (v.workspace_id, v.project_id, v.corpus_version_id)
                WHERE (v.workspace_id, v.project_id, v.id) = (%s, %s, %s)
                    AND v.status = 'frozen' AND c.status = 'frozen'
            """, (*self._scope(scope), body.dataset_version_id))
            if cursor.fetchone() is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Frozen dataset version not found.")
            cursor.execute("""
                INSERT INTO ar.evaluation_protocols
                    (workspace_id, project_id, dataset_version_id, name, operator_version, evaluator_version,
                     primary_metric, direction, reporting_cutoff, minimum_gain, measurement_policy, protocol_sha256, constraints)
                VALUES (%s, %s, %s, %s, %s, %s, 'recall_at_10', 'maximize', 10, %s, %s::jsonb, %s, %s::jsonb)
                ON CONFLICT (workspace_id, project_id, protocol_sha256) DO NOTHING
            """, (*self._scope(scope), body.dataset_version_id, body.name, operator, evaluator, body.minimum_gain,
                  json.dumps({"name": body.measurement_policy}), digest, json.dumps(constraints)))
            cursor.execute("""
                SELECT id FROM ar.evaluation_protocols
                WHERE (workspace_id, project_id, protocol_sha256) = (%s, %s, %s)
            """, (*self._scope(scope), digest))
            return cursor.fetchone()[0]

        protocol = self._write(scope, who, "protocol", key, request_digest, save)
        return next(iter(self.protocols(scope, who, protocol)), None) if protocol else None

    @staticmethod
    def _source_view(scope, row):
        version, source, name, kind, revision, digest, size = row
        return SourceVersionView(id=version, source_id=source, workspace_id=scope.workspace_id,
                                 project_id=scope.project_id, name=name, kind=kind, revision=revision,
                                 content_sha256=digest, size_bytes=size)

    def sources(self, scope, who, source_id=None, version_id=None, *, after=None, limit=None,
                kind=None, status=None):
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return []
            cursor, _ = authorized
            if source_id is None:
                cursor.execute("SELECT DISTINCT ON (source_id) * FROM (" + _SOURCE_VERSIONS + """
                    AND (%s::uuid IS NULL OR s.id >= %s)
                    AND (%s::text IS NULL OR s.status = %s)
                ) versions WHERE (%s::text IS NULL OR kind = %s) ORDER BY source_id, revision DESC LIMIT %s
                """, (*self._scope(scope), after, after, status, status, kind, kind, limit))
            else:
                cursor.execute(_SOURCE_VERSIONS + """
                    AND s.id = %s AND (%s::uuid IS NULL OR v.id = %s)
                    AND (%s::uuid IS NULL OR v.revision <= (
                        SELECT a.revision FROM ar.source_versions a
                        WHERE (a.workspace_id, a.project_id, a.source_id, a.id) =
                            (v.workspace_id, v.project_id, v.source_id, %s) AND a.status = 'ready'
                    ))
                    ORDER BY v.revision DESC LIMIT %s
                """, (*self._scope(scope), source_id, version_id, version_id, after, after, limit))
            return [self._source_view(scope, row) for row in cursor.fetchall()]

    @staticmethod
    def _replay(cursor, keys, digest):
        if keys[-1] is None:
            return None
        cursor.execute("""
            SELECT request_sha256, result_id FROM ar.content_requests
            WHERE (workspace_id, project_id, actor_id, operation, request_key) = (%s, %s, %s, %s, %s)
        """, keys)
        previous = cursor.fetchone()
        if previous is None:
            return None
        if previous[0] != digest:
            raise Problem(409, "IDEMPOTENCY_MISMATCH", "Conflict",
                          "The idempotency key already belongs to a different request.")
        return previous[1]

    def _write(self, scope, who, operation, key, digest, produce, *, prepare=None, preflight=None):
        if prepare is not None:
            with self._authorize(scope.workspace_id, who, write=True) as authorized:
                if authorized is None:
                    return None
                cursor, actor = authorized
                cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)",
                               self._scope(scope))
                state = cursor.fetchone()
                if state is None or state[0] not in ("active", "archived"):
                    return None
                if previous := self._replay(cursor, (*self._scope(scope), actor, operation, key), digest):
                    return previous
                if state[0] != "active":
                    raise Problem(409, "PROJECT_ARCHIVED", "Conflict", "The project is archived.")
                inputs = preflight(cursor) if preflight is not None else None
            prepared = prepare(inputs)
        with self._authorize(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            cursor.execute("""
                SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR UPDATE
            """, self._scope(scope))
            state = cursor.fetchone()
            if state is None or state[0] not in ("active", "archived"):
                return None
            keys = (*self._scope(scope), actor, operation, key)
            if previous := self._replay(cursor, keys, digest):
                return previous
            if state[0] != "active":
                raise Problem(409, "PROJECT_ARCHIVED", "Conflict", "The project is archived.")
            result = produce(cursor, prepared) if prepare is not None else produce(cursor)
            if result is not None and key:
                cursor.execute("""
                    INSERT INTO ar.content_requests
                        (workspace_id, project_id, actor_id, operation, request_key, request_sha256, result_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, (*keys, digest, result))
            return result

    def _artifact(self, cursor, scope, ref, kind, media_type):
        cursor.execute("""
            INSERT INTO ar.artifacts (workspace_id, project_id, kind, bucket, object_key, object_version,
                                      sha256, size_bytes, media_type, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'ready')
            ON CONFLICT (bucket, object_key, object_version) DO NOTHING
        """, (*self._scope(scope), kind, ref.bucket, ref.key, ref.version_id,
              ref.sha256, ref.size_bytes, media_type))
        cursor.execute("""
            SELECT id FROM ar.artifacts
            WHERE (workspace_id, project_id, bucket, object_key, object_version) = (%s, %s, %s, %s, %s)
                AND sha256 = %s AND size_bytes = %s AND status = 'ready'
        """, (*self._scope(scope), ref.bucket, ref.key, ref.version_id, ref.sha256, ref.size_bytes))
        row = cursor.fetchone()
        if row is None:
            raise ObjectStorageError("The stored object does not have a ready artifact reference.")
        return row[0]

    def upload(self, scope, who, storage, content, key, *, name=None, kind=None, source_id=None,
               reference_url=None):
        digest = sha256_hex(content)
        reference, reference_version = reference_ids(scope, reference_url, digest) if reference_url else (None, None)
        identity = fingerprint([name, kind, str(source_id), digest])

        def check_source(cursor):
            if reference:
                cursor.execute("SELECT status FROM ar.sources WHERE (workspace_id, project_id, id) = (%s,%s,%s)",
                               (*self._scope(scope), reference))
                if (state := cursor.fetchone()) is None:
                    return "new"
                if state != ("active",):
                    raise Problem(409, "SOURCE_UNAVAILABLE", "Conflict", "This reference has been retired.")
                cursor.execute(_SOURCE_VERSIONS + " AND s.id = %s AND v.id = %s AND v.content_sha256 = %s",
                               (*self._scope(scope), reference, reference_version, digest))
                return "reuse" if cursor.fetchone() else "revision"
            if source_id is not None:
                cursor.execute("""
                    SELECT 1 FROM ar.sources WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                        AND status = 'active'
                """, (*self._scope(scope), source_id))
                if cursor.fetchone() is None:
                    raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Active source not found.")

        def save(cursor, ref):
            source = reference or source_id or uuid4()
            source_kind = kind
            revision = 1
            # Recheck under the project lock, including writes from other actors.
            action = check_source(cursor) if reference else None
            if action == "reuse":
                return reference_version
            if ref is None:
                raise Problem(409, "SOURCE_UNAVAILABLE", "Conflict", "The saved reference changed.")
            if source_id is None and action != "revision":
                cursor.execute("""
                    INSERT INTO ar.sources (workspace_id, project_id, id, name, kind, status)
                    VALUES (%s, %s, %s, %s, %s, 'active')
                """, (*self._scope(scope), source, name, "technical_note" if kind == "markdown" else "document"))
            else:
                cursor.execute("""
                    SELECT s.kind, coalesce(max(v.revision), 0) + 1
                    FROM ar.sources s LEFT JOIN ar.source_versions v ON
                        (v.workspace_id, v.project_id, v.source_id) = (s.workspace_id, s.project_id, s.id)
                    WHERE (s.workspace_id, s.project_id, s.id) = (%s, %s, %s) AND s.status = 'active'
                    GROUP BY s.kind
                """, (*self._scope(scope), source))
                if (row := cursor.fetchone()) is None:
                    return None
                source_kind = "markdown" if row[0] == "technical_note" else "text"
                revision = row[1]
            artifact = self._artifact(cursor, scope, ref, "source_text", "text/plain")
            version = reference_version or uuid4()
            cursor.execute("""
                INSERT INTO ar.source_versions (workspace_id, project_id, id, source_id, revision, raw_artifact_id,
                                                parsed_artifact_id, content_sha256, parser_version, status, ready_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'ready', now())
            """, (*self._scope(scope), version, source, revision, artifact, artifact,
                  digest, f"browser-{source_kind}-v1"))
            return version

        version = self._write(scope, who, "revision" if source_id else "upload", key, identity, save,
                              preflight=check_source,
                             prepare=lambda action: None if action == "reuse" else storage(
                                 "ar-sources", *self._scope(scope), content))
        if version is None:
            return None
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute(_SOURCE_VERSIONS + " AND v.id = %s", (*self._scope(scope), version))
            return self._source_view(scope, row) if (row := cursor.fetchone()) else None

    def corpora(self, scope, who, corpus_id=None, *, after=None, limit=None):
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return []
            cursor, _ = authorized
            cursor.execute("""
                WITH selected AS (
                    SELECT c.workspace_id, c.project_id, c.id, c.name
                    FROM ar.corpus_versions c
                    WHERE (c.workspace_id, c.project_id) = (%s, %s) AND c.status = 'frozen'
                        AND (%s::uuid IS NULL OR c.id = %s)
                        AND (%s::uuid IS NULL OR c.id >= %s)
                    ORDER BY c.id LIMIT %s
                )
                SELECT c.id, c.name, d.source_id, d.source_version_id, v.content_sha256
                FROM selected c
                JOIN ar.corpus_documents d ON (d.workspace_id, d.project_id, d.corpus_version_id) =
                    (c.workspace_id, c.project_id, c.id)
                JOIN ar.source_versions v ON (v.workspace_id, v.project_id, v.id) =
                    (d.workspace_id, d.project_id, d.source_version_id)
                ORDER BY c.id, d.source_id
            """, (*self._scope(scope), corpus_id, corpus_id, after, after, limit))
            views = {}
            for ident, name, source, version, digest in cursor.fetchall():
                if ident not in views:
                    views[ident] = CorpusView(id=ident, name=name, documents=[])
                views[ident].documents.append(CorpusDocumentView(
                    document_id=source, source_version_id=version, content_sha256=digest))
            return list(views.values())

    def freeze(self, scope, who, storage, body, key, max_bytes):
        versions = sorted(body.source_version_ids)

        def read_manifest(cursor):
            if len(set(versions)) != len(versions):
                raise Problem(422, "DUPLICATE_CORPUS_SOURCE", "Validation Failed",
                              "A corpus can contain one revision of each source.")
            cursor.execute(_SOURCE_VERSIONS + " AND v.id = ANY(%s::uuid[]) ORDER BY s.id",
                           (*self._scope(scope), versions))
            rows = cursor.fetchall()
            if len(rows) != len(versions):
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Ready source version not found.")
            if len({row[1] for row in rows}) != len(rows):
                raise Problem(422, "DUPLICATE_CORPUS_SOURCE", "Validation Failed",
                              "A corpus can contain one revision of each source.")
            if sum(row[-1] for row in rows) > max_bytes:
                raise Problem(413, "CORPUS_TOO_LARGE", "Content Too Large", "A corpus cannot exceed 100 MiB.")
            manifest = json.dumps({
                "schema_version": 1, "name": body.name,
                "documents": [{"document_id": str(source), "source_version_id": str(version),
                               "content_sha256": digest} for version, source, _, _, _, digest, _ in rows],
            }, sort_keys=True, separators=(",", ":")).encode()
            return rows, manifest

        def save(cursor, ref):
            rows, manifest = read_manifest(cursor)
            digest = sha256_hex(manifest)
            if ref.sha256 != digest:
                raise Problem(409, "CORPUS_INPUTS_CHANGED", "Conflict", "The corpus inputs changed. Try again.")
            cursor.execute("""
                SELECT id, status FROM ar.corpus_versions
                WHERE (workspace_id, project_id, manifest_sha256) = (%s, %s, %s)
            """, (*self._scope(scope), digest))
            if existing := cursor.fetchone():
                if existing[1] != "frozen":
                    raise Problem(409, "CORPUS_UNAVAILABLE", "Conflict", "A matching corpus is unavailable.")
                return existing[0]
            artifact = self._artifact(cursor, scope, ref, "corpus_manifest", "application/json")
            corpus = uuid4()
            cursor.execute("""
                INSERT INTO ar.corpus_versions (workspace_id, project_id, id, name, manifest_sha256,
                                               manifest_artifact_id, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'draft')
            """, (*self._scope(scope), corpus, body.name, digest, artifact))
            cursor.executemany("""
                INSERT INTO ar.corpus_documents (workspace_id, project_id, corpus_version_id, source_id, source_version_id)
                VALUES (%s, %s, %s, %s, %s)
            """, [(*self._scope(scope), corpus, row[1], row[0]) for row in rows])
            cursor.execute("""
                UPDATE ar.corpus_versions SET status = 'frozen', frozen_at = now()
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (*self._scope(scope), corpus))
            return corpus

        corpus = self._write(scope, who, "corpus", key, fingerprint([body.name, list(map(str, versions))]), save,
                             preflight=read_manifest,
                             prepare=lambda inputs: storage("ar-sources", *self._scope(scope), inputs[1]))
        return next(iter(self.corpora(scope, who, corpus)), None) if corpus else None
