import json
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from pydantic import ValidationError

from research.experiments.runtime_catalog import (
    PreparationPin, RuntimeCachePin, RuntimeDependency, RuntimeManifest, RuntimeRequest,
    cleanup_candidate, manifest_bytes, resolve_runtime,
)
from research.kernel import Scope
from research.persistence.runtime_catalog import RuntimeCatalog


class RuntimeCatalogTests(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(),project_id=uuid4())
        self.ref = "docker.io/library/python@sha256:"+"a"*64
        self.image = RuntimeManifest(image_ref=self.ref,language="python",version="3.13.2",
                                     platform="linux/amd64",abi="cp313",adapter="research-python-v2",
                                     capabilities=("run","test"))
        self.request = RuntimeRequest(language="python",version="3.13.2",abi="cp313",
                                      platform="linux/amd64",capabilities=("run",))

    def test_exact_immutable_runtime_is_not_a_global_default(self):
        self.assertEqual(sha256(manifest_bytes(self.image)).hexdigest(),self.image.digest)
        self.assertEqual(resolve_runtime(self.request,{self.image.digest:self.image}), (self.image.digest,self.image))
        self.assertIsNone(resolve_runtime(self.request,{}))
        self.assertIsNone(resolve_runtime(self.request,{"c"*64:self.image}))
        other=self.image.model_copy(update={"image_ref":self.ref[:-64]+"b"*64})
        self.assertIsNone(resolve_runtime(self.request,{self.image.digest:self.image,other.digest:other}))
        different=self.request.model_copy(update={"abi":"cp312"})
        self.assertIsNone(resolve_runtime(different,{self.image.digest:self.image}))

    def test_dependency_locks_cannot_smuggle_unreviewed_wheels_or_tags(self):
        wheel=RuntimeDependency(name="example",version="1.0",filename="example-1.0-py3-none-any.whl",
                                sha256="b"*64,requires=("unreviewed",))
        with self.assertRaises(ValidationError):
            RuntimeManifest.model_validate(self.image.model_dump() | {"image_ref":"python:latest"})
        with self.assertRaises(ValidationError):
            RuntimeManifest.model_validate(self.image.model_dump() | {
                "dependencies":(wheel,), "dependency_roots":("example",)})

    def test_catalog_verifies_sql_scope_and_returned_digest(self):
        cursor=Mock()
        cursor.fetchone.return_value=(True,)
        cursor.fetchall.return_value=[(self.image.digest,json.loads(manifest_bytes(self.image)))]
        self.assertEqual(RuntimeCatalog.select_image(cursor,self.scope),self.ref)
        self.assertEqual(cursor.execute.call_args.args[1],(self.scope.workspace_id,self.scope.project_id,None))
        cursor.fetchall.return_value=[("b"*64,json.loads(manifest_bytes(self.image)))]
        with self.assertRaises(PermissionError):
            RuntimeCatalog.approved_image(cursor,self.scope,self.ref)
        cursor.fetchone.return_value=(False,)
        self.assertFalse(RuntimeCatalog.approved_image(cursor,self.scope,self.ref))

    def test_preparation_quota_and_cleanup_are_scoped_and_version_exact(self):
        data=dict(base_image_ref=self.ref,platform="linux/amd64",recipe_sha256="b"*64,
                  lock_sha256="c"*64,compressed_bytes=1024,staging_bytes=1024,native_cache_bytes=1024,
                  retained_bytes=1024)
        self.assertEqual(len(PreparationPin(**data).request_sha256),64)
        with self.assertRaises(ValidationError):
            PreparationPin(**(data | {"native_cache_bytes":8*1024**3}))
        pin=RuntimeCachePin(workspace_id=self.scope.workspace_id,project_id=self.scope.project_id,
                            image_digest=self.image.image_digest,runtime_sha256=self.image.digest,
                            object_version="v1",object_sha256="d"*64,object_bytes=1024)
        self.assertEqual(cleanup_candidate(pin,self.scope,active_refs=0,revoked=True,last_ready=False),
                         (pin.object_key,"v1"))
        self.assertIsNone(cleanup_candidate(pin,self.scope,active_refs=1,revoked=True,last_ready=False))
        self.assertIsNone(cleanup_candidate(pin,self.scope,active_refs=0,revoked=True,last_ready=True))

