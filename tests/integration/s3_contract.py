"""Check a provisioned S3-compatible service using its real SDK and identities."""

import hashlib
import os
import unittest
from uuid import uuid4

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError


def client(role: str):
    credentials = {} if role == "anonymous" else {
        "aws_access_key_id": os.environ[f"RECURSION_S3_{role}_ACCESS_KEY"],
        "aws_secret_access_key": os.environ[f"RECURSION_S3_{role}_SECRET_KEY"],
    }
    return boto3.client(
        "s3", endpoint_url=os.environ["RECURSION_S3_ENDPOINT"], region_name="us-east-1",
        config=Config(
            signature_version=UNSIGNED if role == "anonymous" else "s3v4",
            s3={"addressing_style": "path"}, connect_timeout=5, read_timeout=10,
        ),
        **credentials,
    )


class ObjectStoreContract(unittest.TestCase):
    def test_signed_scopes_versioned_read_and_conditional_write(self):
        storage = client("ADMIN")
        writer = client("ARTIFACT")
        evaluator = client("EVALUATOR")
        anonymous = client("anonymous")
        for bucket in ("ar-sources", "ar-artifacts", "ar-benchmarks"):
            self.assertEqual(storage.get_bucket_versioning(Bucket=bucket).get("Status"), "Enabled")

        key = f"contract-test/{uuid4().hex}"
        for bucket in ("ar-artifacts", "ar-benchmarks"):
            # Register cleanup before writing so it also runs after an assertion failure.
            self.addCleanup(self.remove_test_versions, storage, bucket, key)

        storage.put_object(Bucket="ar-benchmarks", Key=key, Body=b"synthetic relevance labels")
        for forbidden in (writer, anonymous):
            with self.assertRaises(ClientError) as denied:
                forbidden.get_object(Bucket="ar-benchmarks", Key=key)
            self.assertEqual(denied.exception.response["ResponseMetadata"]["HTTPStatusCode"], 403)
        with evaluator.get_object(Bucket="ar-benchmarks", Key=key)["Body"] as body:
            self.assertEqual(body.read(), b"synthetic relevance labels")

        bucket = "ar-artifacts"
        content = b"first report version"
        first = writer.put_object(Bucket=bucket, Key=key, Body=content, IfNoneMatch="*")["VersionId"]
        with self.assertRaises(ClientError) as conflict:
            writer.put_object(Bucket=bucket, Key=key, Body=b"unexpected overwrite", IfNoneMatch="*")
        self.assertEqual(conflict.exception.response["ResponseMetadata"]["HTTPStatusCode"], 412)
        second = storage.put_object(Bucket=bucket, Key=key, Body=b"second report version")["VersionId"]
        self.assertNotIn(first, ("", "null"))
        self.assertNotEqual(first, second)
        with writer.get_object(Bucket=bucket, Key=key, VersionId=first)["Body"] as body:
            self.assertEqual(hashlib.sha256(body.read()).digest(), hashlib.sha256(content).digest())

    @staticmethod
    def remove_test_versions(storage, bucket, key):
        versions = storage.get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=key)
        for page in versions:
            for entry in (*page.get("Versions", []), *page.get("DeleteMarkers", [])):
                if entry["Key"] == key:
                    storage.delete_object(Bucket=bucket, Key=key, VersionId=entry["VersionId"])


if __name__ == "__main__":
    unittest.main()
