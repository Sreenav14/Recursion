"""Register an already published numeric development split using the private importer.

The caller owns upload/cleanup and supplies a trusted verifier for scoped,
versioned storage. This operation never grants evaluation or execution approval.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from uuid import UUID, uuid5

from ..api.object_storage import ObjectRef
from ..experiments.research_environment import ObjectDatasetHandle
from ..experiments.research_objects import dataset_object_key
from ..kernel import Scope, fingerprint
from .development_inputs import PreparedDevelopmentInputs, prepare_development_inputs
from .private_import import InvalidBenchmarkImport, SCOPE, _acknowledge_import, _importer_scope


@dataclass(frozen=True, slots=True)
class NumericRegistration:
    handle: ObjectDatasetHandle
    split_id: UUID
    manifest_sha256: str
    sample_count: int
    feature: ObjectRef
    cases: ObjectRef = field(repr=False)


def development_registration(scope, dataset_id, version_id, prepared, *, feature_version, case_version):
    """Map the bounded trusted forecast output onto exact shared registry keys."""
    if (type(scope) is not Scope or type(prepared) is not PreparedDevelopmentInputs
            or type(feature_version) is not str or type(case_version) is not str
            or any(not v.isprintable() or v.lower() == "null" or not 1 <= len(v) <= 1024
                   for v in (feature_version, case_version))):
        raise InvalidBenchmarkImport("Expected an exact scoped, versioned development bundle.")
    if (sha256(prepared.features).hexdigest() != prepared.features_sha256
            or sha256(prepared.development_cases).hexdigest() != prepared.cases_sha256
            or type(prepared.sample_count) is not int or not 1 <= prepared.sample_count <= 1000):
        raise InvalidBenchmarkImport("Prepared inputs no longer match their version pins.")
    handle = ObjectDatasetHandle(scope.workspace_id, scope.project_id, dataset_id, version_id,
                                 sha256(prepared.features).hexdigest(), prepared.schema_sha256, len(prepared.features),
                                 prepared.media_type, "development_features")
    split = uuid5(version_id, "development")
    case_sha = sha256(prepared.development_cases).hexdigest()
    manifest = fingerprint({"intake": prepared.manifest_sha256,
                            "feature_version": feature_version, "case_version": case_version})
    return NumericRegistration(handle, split, manifest, prepared.sample_count,
        ObjectRef("ar-sources", dataset_object_key(handle), feature_version, handle.content_sha256, handle.byte_count),
        ObjectRef("ar-benchmarks", f"research-development-cases/{scope.workspace_id}/{scope.project_id}/{split}/{case_sha}",
                  case_version, case_sha, len(prepared.development_cases)))


def register_development_dataset(connection, scope, *, dataset_id, version_id, name, prepared,
                              feature_version, case_version, verify_features, verify_cases, claim_token=None, mark_registered=None):
    """Verify separate versions and freeze their registry pins atomically.

    Separate trusted verifiers keep this importer from needing a single broad
    storage credential. The caller must not pass a sandbox or API reader here.
    """
    if type(name) is not str or not 1 <= len(name.strip()) <= 120:
        raise InvalidBenchmarkImport("Dataset name must be 1-120 characters.")
    name = name.strip()
    pins = development_registration(scope, dataset_id, version_id, prepared,
                                 feature_version=feature_version, case_version=case_version)
    verify_features(pins.feature)
    verify_cases(pins.cases)
    ids = (scope.workspace_id, scope.project_id)
    with connection.transaction(), connection.cursor() as cursor:
        _importer_scope(cursor, scope.workspace_id)
        cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id,id)=(%s,%s)", ids)
        if cursor.fetchone() != ("active",):
            raise InvalidBenchmarkImport("The project is no longer active.")
        for key in (f"private-version:{version_id}", f"private-dataset:{dataset_id}"):
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                           (f"{scope.workspace_id}/{scope.project_id}/{key}",))
        cursor.execute(f"SELECT name FROM ar.datasets WHERE {SCOPE} AND id=%s", (*ids, dataset_id))
        dataset = cursor.fetchone()
        if dataset is not None and dataset != (name,):
            raise InvalidBenchmarkImport("The dataset already has a different name.")
        case = pins.cases
        cursor.execute(f"""
            SELECT v.dataset_id,v.manifest_sha256,v.status,v.input_kind,
                   s.split_sha256,s.query_count,o.bucket,o.object_key,o.object_version,o.size_bytes
            FROM ar.dataset_versions v
            LEFT JOIN ar.benchmark_splits s ON (s.workspace_id,s.project_id,s.dataset_version_id,s.id)
               =(v.workspace_id,v.project_id,v.id,%s)
            LEFT JOIN vault.split_objects o ON (o.workspace_id,o.project_id,o.split_id,o.kind)
               =(s.workspace_id,s.project_id,s.id,'qrels')
            WHERE (v.workspace_id,v.project_id,v.id)=(%s,%s,%s)
        """, (pins.split_id, *ids, version_id))
        current = cursor.fetchone()
        if current is not None:
            if current != (dataset_id,pins.manifest_sha256,"frozen","numeric_development",case.sha256,
                           pins.sample_count,case.bucket,case.key,case.version_id,case.size_bytes):
                raise InvalidBenchmarkImport("This version already refers to different inputs.")
            if mark_registered is not None:
                mark_registered(cursor, pins)
            _acknowledge_import(cursor, ids, version_id, claim_token)
            return pins
        if dataset is None:
            cursor.execute("INSERT INTO ar.datasets (workspace_id,project_id,id,name) VALUES (%s,%s,%s,%s)",
                           (*ids, dataset_id, name))
        cursor.execute(f"SELECT coalesce(max(revision),0)+1 FROM ar.dataset_versions WHERE {SCOPE} AND dataset_id=%s",
                       (*ids, dataset_id))
        revision = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO ar.dataset_versions
                (workspace_id,project_id,id,dataset_id,input_kind,revision,manifest_sha256,status,development_source)
            VALUES (%s,%s,%s,%s,'numeric_development',%s,%s,'draft',%s::jsonb)
        """, (*ids, version_id, dataset_id, revision, pins.manifest_sha256,
              prepared.source_declaration.decode('ascii')))
        cursor.execute("""
            INSERT INTO ar.benchmark_splits
                (workspace_id,project_id,id,dataset_version_id,split,split_sha256,query_count)
            VALUES (%s,%s,%s,%s,'development',%s,%s)
        """, (*ids, pins.split_id, version_id, case.sha256, pins.sample_count))
        cursor.execute("""
            INSERT INTO vault.split_objects
                (workspace_id,project_id,split_id,kind,bucket,object_key,object_version,sha256,size_bytes)
            VALUES (%s,%s,%s,'qrels',%s,%s,%s,%s,%s)
        """, (*ids, pins.split_id, case.bucket, case.key, case.version_id, case.sha256, case.size_bytes))
        cursor.execute(f"UPDATE ar.dataset_versions SET status='frozen',frozen_at=now() WHERE {SCOPE} AND id=%s",
                       (*ids, version_id))
        if mark_registered is not None:
            mark_registered(cursor, pins)
        _record_feature_receipt(cursor, pins, scalar_attestation=prepared.scalar_reference_attestation)
        _acknowledge_import(cursor, ids, version_id, claim_token)
    return pins


def _record_feature_receipt(cursor, pins, *, scalar_attestation=None):
    """Write only on first freeze, in the same transaction as import acknowledgement."""
    cursor.execute("SELECT to_regclass('ar.numeric_development_features') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return
    h = pins.handle
    if scalar_attestation is not None:
        cursor.execute("SELECT to_regprocedure('ar.scalar_reference_attestation(uuid,uuid,uuid,uuid,text)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            raise InvalidBenchmarkImport("The reviewed scalar training format is not enabled on this deployment.")
        cursor.execute("""
            INSERT INTO ar.numeric_development_features
              (workspace_id,project_id,dataset_id,dataset_version_id,dataset_manifest_sha256,
               object_version,feature_sha256,feature_schema_sha256,feature_bytes,feature_media_type,reference_attestation)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
        """, (h.workspace_id, h.project_id, h.dataset_id, h.version_id, pins.manifest_sha256,
              pins.feature.version_id, h.content_sha256, h.schema_sha256, h.byte_count, h.media_type,
              scalar_attestation.decode("ascii")))
        return
    cursor.execute("""
        INSERT INTO ar.numeric_development_features
          (workspace_id,project_id,dataset_id,dataset_version_id,dataset_manifest_sha256,
           object_version,feature_sha256,feature_schema_sha256,feature_bytes,feature_media_type)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (h.workspace_id, h.project_id, h.dataset_id, h.version_id, pins.manifest_sha256,
          pins.feature.version_id, h.content_sha256, h.schema_sha256, h.byte_count, h.media_type))



def publish_queued_development(connection, scope_ids, *, dataset_id, version_id, name, content, spec,
                            token, publisher):
    """Prepare the claimed upload; the trusted publisher owns scoped storage and cleanup."""
    if type(spec) is not dict or set(spec) != {"source_sha256"}:
        raise InvalidBenchmarkImport("A bounded development import checksum is required.")
    prepared = prepare_development_inputs(content, **spec)
    scope = Scope(workspace_id=scope_ids[0], project_id=scope_ids[1])
    # Version IDs do not affect object keys; the real versions are required
    # once the publisher has written both paths and before registration.
    keys = development_registration(scope, dataset_id, version_id, prepared,
                                 feature_version="unpublished", case_version="unpublished")
    feature, case = publisher.publish(scope, keys.feature.key, prepared.features,
                                      keys.cases.key, prepared.development_cases)
    return register_development_dataset(
        connection, scope, dataset_id=dataset_id, version_id=version_id, name=name, prepared=prepared,
        feature_version=feature, case_version=case, claim_token=token,
        verify_features=lambda ref: publisher.verify_features(scope, ref),
        verify_cases=lambda ref: publisher.verify_cases(scope, ref),
        mark_registered=publisher.registered,
    )



class ScopedDevelopmentPublisher:
    """Publish and verify two immutable objects through separately scoped stores."""

    def __init__(self, scope, features, cases, staging):
        if type(scope) is not Scope or features is cases:
            raise ValueError("Candidate features and evaluator cases require separate stores.")
        self.scope, self.features, self.cases, self.staging = scope, features, cases, staging

    def _scope(self, scope):
        if scope != self.scope:
            raise PermissionError("Dataset publisher cannot cross project scope.")

    def publish(self, scope, feature_key, features, case_key, cases):
        self._scope(scope)
        versions = []
        for store, bucket, key, payload in (
            (self.features, "ar-sources", feature_key, features),
            (self.cases, "ar-benchmarks", case_key, cases),
        ):
            self.staging.begin(bucket, key)
            version = store.put_stream(bucket, key, BytesIO(payload),
                                       size_bytes=len(payload), sha256=sha256(payload).hexdigest())
            self.staging.written(bucket, key, version)
            versions.append(version)
        return tuple(versions)

    def verify_features(self, scope, ref):
        self._scope(scope)
        self.features.verify(ref)

    def verify_cases(self, scope, ref):
        self._scope(scope)
        self.cases.verify(ref)

    def registered(self, cursor, pins):
        for ref in (pins.feature, pins.cases):
            self.staging.registered(cursor, ref.bucket, ref.key, ref.version_id)
